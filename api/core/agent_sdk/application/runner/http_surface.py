"""Agent Runner HTTP surface (§5) — the container's :8080 endpoints.

An aiohttp application that exposes one App container's Runner API. It is the
thin transport adapter over Task 4's ``SessionRegistry`` / ``SessionActor``
(PoEAA: parse the request, call the actor, serialise the reply). No business
policy lives here; the state machine owns Run semantics.

Endpoints (contract §5):

- ``GET  /health``                     liveness, no auth
- ``GET  /app-events``                 app-scoped invalidation SSE (阶段 C)
- ``POST /sessions/{id}/messages``     enqueue + stream this Run's SSE
- ``POST /sessions/{id}/stop``         interrupt the active Run
- ``GET  /sessions``                   list_sessions projection
- ``GET  /sessions/{id}/messages``     get_session_messages projection
- ``POST /sessions/{id}/close``        disconnect the client (keeps files)
- ``DELETE /sessions/{id}``            delete one session's transcript (busy-checked)
- ``POST /sessions/delete-many``       batch-delete transcripts (一键清空归档)
- ``POST /sessions/run-status``        read-only running/idle projection

Auth: every endpoint except ``/health`` requires ``Authorization: Bearer
<token>`` matching the per-container token the Node Agent injected. Missing or
wrong token → 401.

SSE: the messages endpoint emits Dify's single-line ``data: {json}\\n\\n`` frames
(no SSE ``event:`` line) plus a ``: ping`` comment every ``ping_interval``
seconds. It streams only the events of the Run its own request started —
identified by the ``run_id`` on the first ``message_accepted`` — and closes when
that Run reaches its terminal (``message_end`` or ``error``); the Session stays
open for the next message.

This module is application-layer and MUST NOT import ``claude_agent_sdk`` or
``docker``. SDK session reads come through the injected :class:`SessionReader`
Protocol, whose concrete implementation lives behind the adapter boundary.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from aiohttp import web
from pydantic import ValidationError

from core.agent_sdk.application.attachments.content import (
    AttachmentContent,
    AttachmentContentInvalidError,
    AttachmentContentNotFoundError,
    AttachmentContentTooLargeError,
    AttachmentContentUnsupportedError,
)
from core.agent_sdk.application.contracts import (
    ExecuteRunCommand,
    ResolveInteractionCommand,
    RunExecution,
    SendMessageCommand,
    SetModelCommand,
    SetPermissionModeCommand,
    SseEvent,
    StopCommand,
)
from core.agent_sdk.application.runner.app_event_bus import AppEventBus, AppRuntimeEvent
from core.agent_sdk.application.runner.interaction_broker import (
    InteractionAlreadyResolvedError,
    InteractionNotFoundError,
)
from core.agent_sdk.application.runner.message_projection import project_messages, project_sessions
from core.agent_sdk.application.runner.session_actor import (
    _PING,
    RunNotActiveError,
    RuntimeControlError,
    SessionBusyError,
)

_TOKEN_KEY = web.AppKey("runner_token", str)
_REGISTRY_KEY = web.AppKey("session_registry", object)
_READER_KEY = web.AppKey("session_reader", object)
_PING_KEY = web.AppKey("ping_interval", float)

# Default graceful-drain budget (seconds) applied when the Node Agent does not
# specify one on ``POST /drain``. Bounds the pre-teardown wait so a stuck run
# never blocks a config-save rebuild — matches the caller's 5s in the node hop.
_DRAIN_TIMEOUT_SECONDS = 5.0


@runtime_checkable
class SessionReader(Protocol):
    """Read-only projection source for list/get endpoints (contract §3.3 / §6).

    Backed by the Claude SDK ``list_sessions`` / ``get_session_messages`` behind
    the adapter boundary; this Protocol keeps the surface SDK-agnostic. Both
    methods return plain dict-like rows that :mod:`message_projection` maps to the
    neutral view shapes.
    """

    async def list_sessions(self) -> list[dict[str, Any]]:
        """Raw session rows for the ``GET /sessions`` projection."""
        ...

    async def get_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        """Raw message rows for ``GET /sessions/{id}/messages``."""
        ...

    async def get_attachment_content(self, session_id: str, message_uuid: str, block_index: int) -> AttachmentContent:
        """Read one validated attachment block from the SDK current chain."""
        ...


class _ActorLike(Protocol):
    async def enqueue(
        self, command: SendMessageCommand | StopCommand | SetPermissionModeCommand | SetModelCommand
    ) -> None: ...
    async def start_run(self, command: SendMessageCommand) -> RunExecution: ...
    async def execute_control(self, command: SetPermissionModeCommand | SetModelCommand) -> None: ...
    async def resolve_interaction(self, command: ResolveInteractionCommand) -> None: ...
    def events(self, ping_interval: float | None = None) -> AsyncGenerator[object, None]: ...
    async def stop(self, run_id: str | None = None) -> None: ...
    async def close(self) -> None: ...


class _RegistryLike(Protocol):
    app_events: AppEventBus

    async def get_or_create(self, session_id: str) -> _ActorLike: ...
    def note_trigger_instruction(self, session_id: str, instruction: str | None) -> None: ...
    def get(self, session_id: str) -> _ActorLike | None: ...
    async def close(self, session_id: str) -> None: ...
    async def drain_all(self, timeout: float) -> int: ...
    async def reap_idle(self) -> int: ...
    async def delete(self, session_id: str) -> str: ...
    async def delete_many(self, session_ids: list[str]) -> dict[str, list[str]]: ...
    def run_statuses(self, session_ids: list[str]) -> dict[str, str]: ...


_Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@web.middleware
async def _bearer_auth_middleware(request: web.Request, handler: _Handler):
    """Reject unauthenticated or structurally invalid runtime requests."""
    if request.path != "/health":
        expected = request.app[_TOKEN_KEY]
        provided = request.headers.get("Authorization", "")
        if provided != f"Bearer {expected}":
            raise web.HTTPUnauthorized(text=json.dumps({"code": "unauthorized"}), content_type="application/json")
    try:
        return await handler(request)
    except ValidationError as error:
        raise web.HTTPUnprocessableEntity(
            text=json.dumps({"code": "invalid_request", "details": error.errors()}),
            content_type="application/json",
        ) from error


async def _health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _post_messages(request: web.Request) -> web.StreamResponse:
    """Inject the message into the session and return 200 immediately.

    The message is enqueued to the actor (which injects it to the SDK — mid-turn
    if a run is in flight) and this returns at once. The run's events are NOT
    streamed on this response: they flow on the session-level ``GET
    /sessions/{id}/events`` long-lived channel, so one session has one event
    stream shared by all subscribers rather than one stream per message.
    """
    session_id = request.match_info["session_id"]
    body = await request.json()
    command = SendMessageCommand.model_validate(body)

    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = await registry.get_or_create(session_id)
    try:
        await actor.enqueue(command)
    except RuntimeControlError as error:
        return web.json_response({"code": "runtime_control_rejected", "message": str(error)}, status=409)
    return web.json_response({"accepted": True})


async def _post_run(request: web.Request) -> web.StreamResponse:
    """Atomically start one Service Run and stream only that Run to terminal."""
    session_id = request.match_info["session_id"]
    command = ExecuteRunCommand.model_validate(await request.json())
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    # Must land before the actor opens: the system prompt is fixed at CLI start.
    registry.note_trigger_instruction(session_id, command.trigger_instruction)
    actor = await registry.get_or_create(session_id)
    try:
        execution = await actor.start_run(command)
    except SessionBusyError as error:
        return web.json_response({"code": "session_busy", "message": str(error)}, status=409)
    except RuntimeControlError as error:
        # The actor closed while a resume raced it (e.g. an ephemeral recycle
        # whose disconnect retry is still pending): a retriable 409, not a 500.
        return web.json_response({"code": "runtime_control_rejected", "message": str(error)}, status=409)

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Run-ID": execution.run_id,
        },
    )
    await response.prepare(request)
    try:
        async for event in execution.events:
            await _write_event(response, event)
    finally:
        await execution.events.aclose()
    await response.write_eof()
    return response


async def _get_events(request: web.Request) -> web.StreamResponse:
    """Session-level SSE: stream ALL of the session's events until close.

    One long-lived channel per subscriber (broadcast in the actor), carrying
    every run's events plus system notices. Multiple subscribers (the client's
    own connection, or onlookers) each get the full stream. The subscription is
    unregistered when this generator is closed (connection dropped) so a
    disconnected client never leaks its queue.
    """
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    ping_interval: float = request.app[_PING_KEY]
    actor = await registry.get_or_create(session_id)

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    events = actor.events(ping_interval=ping_interval)
    try:
        await _pump_all_events(response, events)
    finally:
        # Close the generator even when the client drops mid-stream (write raise
        # ClientConnectionResetError): otherwise the generator's own finally —
        # which unregisters the subscriber and fires notify_state_change — never
        # runs, the subscriber count stays >0, and the reclaim scheduler leaves
        # the session parked forever.
        await events.aclose()
    await response.write_eof()
    return response


async def _pump_all_events(response: web.StreamResponse, events: AsyncGenerator[object, None]) -> None:
    """Forward every event of the session (no run filtering) until the stream ends.

    The generator yields ``_PING`` on idle so the heartbeat does not require the
    caller to cancel iteration (which would terminate the generator).
    """
    async for item in events:
        if item is _PING:
            await response.write(b": ping\n\n")
            continue
        assert isinstance(item, SseEvent)
        await _write_event(response, item)


async def _write_event(response: web.StreamResponse, event: SseEvent) -> None:
    payload = json.dumps(event.to_wire(), ensure_ascii=False)
    await response.write(f"data: {payload}\n\n".encode())


async def _get_app_events(request: web.Request) -> web.StreamResponse:
    """App-scoped SSE: stream AppEventBus invalidation notifications until close.

    Unlike the session-level ``_get_events``, this channel is app-scoped — the
    subscription lives for the whole (app_id, role) Runner instance, so it must
    survive session switches (the precise bug this feature fixes). Each
    subscriber drains its own bounded queue and is unregistered on disconnect so
    a dropped client never leaks a queue (contract §4.1).
    """
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    ping_interval: float = request.app[_PING_KEY]

    response = web.StreamResponse(
        status=200,
        headers={
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
    await response.prepare(request)

    queue = registry.app_events.subscribe()
    try:
        await _pump_app_events(response, queue, ping_interval)
    finally:
        registry.app_events.unsubscribe(queue)
    await response.write_eof()
    return response


async def _pump_app_events(
    response: web.StreamResponse, queue: asyncio.Queue[AppRuntimeEvent], ping_interval: float
) -> None:
    """Drain one app-events queue, emitting a heartbeat comment while idle.

    ``queue.get`` is bounded by ``wait_for`` so an idle stream still writes a
    ``: ping`` comment periodically (the client needs it to detect a silent
    drop); the bounded drop-oldest queue guarantees a stalled subscriber never
    blocks the producer on the run-settle path.
    """
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=ping_interval)
        except TimeoutError:
            await response.write(b": ping\n\n")
            continue
        await _write_app_event(response, event)


async def _write_app_event(response: web.StreamResponse, event: AppRuntimeEvent) -> None:
    payload = json.dumps(event.model_dump(mode="json"), ensure_ascii=False)
    await response.write(f"data: {payload}\n\n".encode())


async def _post_stop(request: web.Request) -> web.Response:
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = registry.get(session_id)
    if actor is not None:
        command = StopCommand.model_validate(await request.json())
        try:
            await actor.stop(run_id=command.run_id)
        except RunNotActiveError as error:
            return web.json_response({"code": "run_not_active", "message": str(error)}, status=409)
        except RuntimeControlError as error:
            return web.json_response({"code": "runtime_control_rejected", "message": str(error)}, status=409)
    return web.json_response({"accepted": True})


async def _post_resolve_interaction(request: web.Request) -> web.Response:
    """Answer one pending HITL interaction (§4.1).

    Routed to the live actor's InteractionBroker out of band (not the command
    queue) so it resolves the pending ``can_use_tool`` future immediately. A
    missing actor / unknown request is a 404; a second answer is a 409. The
    control plane already enforced takeover authority before reaching here.
    """
    session_id = request.match_info["session_id"]
    request_id = request.match_info["request_id"]
    body = await request.json()
    command = ResolveInteractionCommand.model_validate({**body, "request_id": request_id})
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = registry.get(session_id)
    if actor is None:
        return web.json_response({"code": "interaction_not_found"}, status=404)
    try:
        await actor.resolve_interaction(command)
    except InteractionNotFoundError:
        return web.json_response({"code": "interaction_not_found"}, status=404)
    except InteractionAlreadyResolvedError:
        return web.json_response({"code": "interaction_already_resolved"}, status=409)
    return web.json_response({"accepted": True, "request_id": request_id})


async def _post_permission_mode(request: web.Request) -> web.Response:
    """Switch the session's permission mode (§4.2) via a serialized control command."""
    session_id = request.match_info["session_id"]
    body = await request.json()
    command = SetPermissionModeCommand.model_validate(body)
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = await registry.get_or_create(session_id)
    try:
        await actor.execute_control(command)
    except RuntimeControlError as error:
        return web.json_response({"code": "runtime_control_rejected", "message": str(error)}, status=409)
    return web.json_response({"accepted": True})


async def _post_model(request: web.Request) -> web.Response:
    """Switch the session's model (§4.3) via a serialized control command."""
    session_id = request.match_info["session_id"]
    body = await request.json()
    command = SetModelCommand.model_validate(body)
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = await registry.get_or_create(session_id)
    try:
        await actor.execute_control(command)
    except RuntimeControlError as error:
        return web.json_response({"code": "runtime_control_rejected", "message": str(error)}, status=409)
    return web.json_response({"accepted": True})


async def _post_drain(request: web.Request) -> web.Response:
    """Gracefully drain every session's in-flight run before container teardown.

    App-scoped (the Runner serves one App): the Node Agent calls this just before
    destroying the container on a config-save rebuild, so each active run is
    interrupted and awaited to its ``agent_stopped`` terminal — the front-end
    sees a neutral stop over its live events stream instead of a hard-cut. The
    optional ``timeout`` bounds the wait (default :data:`_DRAIN_TIMEOUT_SECONDS`);
    a run that does not finish in time is simply not counted (best-effort — the
    caller destroys the container regardless).
    """
    timeout = _DRAIN_TIMEOUT_SECONDS
    if request.can_read_body:
        try:
            body = await request.json()
        except (ValueError, json.JSONDecodeError):
            body = None
        if isinstance(body, dict) and isinstance(body.get("timeout"), (int, float)):
            timeout = float(body["timeout"])
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    drained = await registry.drain_all(timeout)
    return web.json_response({"drained": drained})


async def _post_close(request: web.Request) -> web.Response:
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    await registry.close(session_id)
    return web.json_response({"closed": True})


async def _delete_session(request: web.Request) -> web.Response:
    """Delete one session's transcript, busy-checked by its live actor (§4.8).

    ``busy`` → 409 (Catalog unchanged, retry); a filesystem delete failure → 500
    ``session_delete_failed`` (the control plane keeps the session ``deleting``
    and retries). The 500 here is mapped to the public 503 by the Node gateway.
    """
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    try:
        result = await registry.delete(session_id)
    except OSError:
        return web.json_response({"code": "session_delete_failed"}, status=500)
    if result == "busy":
        return web.json_response({"code": "session_busy"}, status=409)
    return web.json_response({"deleted": True})


async def _delete_many_sessions(request: web.Request) -> web.Response:
    """Batch-delete transcripts in one RPC (一键清空归档, §4.9).

    Busy sessions are skipped into ``busy`` (never implicitly stopped/awaited);
    an id whose unlink failed is in neither list, so the Catalog only drops rows
    whose transcript delete the Node confirmed.
    """
    body = await request.json()
    session_ids = body.get("session_ids") if isinstance(body, dict) else None
    if not isinstance(session_ids, list) or not all(isinstance(sid, str) for sid in session_ids):
        return web.json_response({"code": "invalid_request"}, status=422)
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    result = await registry.delete_many(session_ids)
    return web.json_response(result)


async def _post_run_status(request: web.Request) -> web.Response:
    """Read-only ``run_status`` projection for a batch of session ids (§3.3).

    The Node reports ``"running"`` for a live actor with an in-flight/queued run
    and ``"idle"`` otherwise (including ids with no live actor). Purely a display
    marker — never persisted and never used in any business decision.
    """
    body = await request.json()
    session_ids = body.get("session_ids") if isinstance(body, dict) else None
    if not isinstance(session_ids, list) or not all(isinstance(sid, str) for sid in session_ids):
        return web.json_response({"code": "invalid_request"}, status=422)
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    return web.json_response(registry.run_statuses(session_ids))


async def _get_sessions(request: web.Request) -> web.Response:
    reader: SessionReader = request.app[_READER_KEY]
    rows = await reader.list_sessions()
    return web.json_response(project_sessions(rows))


async def _get_session_messages(request: web.Request) -> web.Response:
    session_id = request.match_info["session_id"]
    reader: SessionReader = request.app[_READER_KEY]
    rows = await reader.get_session_messages(session_id)
    views = [view.model_dump() for view in project_messages(rows)]
    return web.json_response(views)


async def _get_attachment_content(request: web.Request) -> web.Response:
    reader: SessionReader = request.app[_READER_KEY]
    try:
        block_index = int(request.match_info["block_index"])
        if block_index < 0:
            raise ValueError
    except ValueError as error:
        raise web.HTTPNotFound(
            text=json.dumps({"code": "attachment_not_found"}), content_type="application/json"
        ) from error
    try:
        attachment = await reader.get_attachment_content(
            request.match_info["session_id"], request.match_info["message_uuid"], block_index
        )
    except AttachmentContentNotFoundError as error:
        raise web.HTTPNotFound(
            text=json.dumps({"code": "attachment_not_found"}), content_type="application/json"
        ) from error
    except AttachmentContentUnsupportedError as error:
        raise web.HTTPUnsupportedMediaType(
            text=json.dumps({"code": "attachment_unsupported"}), content_type="application/json"
        ) from error
    except AttachmentContentInvalidError as error:
        raise web.HTTPUnprocessableEntity(
            text=json.dumps({"code": "attachment_invalid"}), content_type="application/json"
        ) from error
    except AttachmentContentTooLargeError as error:
        raise web.HTTPRequestEntityTooLarge(
            max_size=0,
            actual_size=0,
            text=json.dumps({"code": "attachment_too_large"}),
            content_type="application/json",
        ) from error
    headers = attachment.headers(download=request.query.get("download", "false").lower() == "true")
    return web.Response(body=attachment.content, content_type=attachment.media_type, headers=headers)


def create_runner_app(
    *,
    registry: _RegistryLike,
    token: str,
    session_reader: SessionReader,
    ping_interval: float = 15.0,
) -> web.Application:
    """Build the Runner aiohttp app wired to the registry, token, and reader."""
    app = web.Application(middlewares=[_bearer_auth_middleware])
    app[_TOKEN_KEY] = token
    app[_REGISTRY_KEY] = registry
    app[_READER_KEY] = session_reader
    app[_PING_KEY] = ping_interval

    app.router.add_get("/health", _health)
    app.router.add_get("/app-events", _get_app_events)
    app.router.add_post("/sessions/{session_id}/messages", _post_messages)
    app.router.add_post("/sessions/{session_id}/runs", _post_run)
    app.router.add_get("/sessions/{session_id}/events", _get_events)
    app.router.add_post("/sessions/{session_id}/stop", _post_stop)
    app.router.add_post("/sessions/{session_id}/interactions/{request_id}/resolve", _post_resolve_interaction)
    app.router.add_post("/sessions/{session_id}/runtime/permission-mode", _post_permission_mode)
    app.router.add_post("/sessions/{session_id}/runtime/model", _post_model)
    app.router.add_post("/drain", _post_drain)
    app.router.add_post("/sessions/{session_id}/close", _post_close)
    app.router.add_delete("/sessions/{session_id}", _delete_session)
    app.router.add_post("/sessions/delete-many", _delete_many_sessions)
    app.router.add_post("/sessions/run-status", _post_run_status)
    app.router.add_get("/sessions", _get_sessions)
    app.router.add_get("/sessions/{session_id}/messages", _get_session_messages)
    app.router.add_get(
        "/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content",
        _get_attachment_content,
    )
    return app

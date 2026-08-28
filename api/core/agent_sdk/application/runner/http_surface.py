"""Agent Runner HTTP surface (§5) — the container's :8080 endpoints.

An aiohttp application that exposes one App container's Runner API. It is the
thin transport adapter over Task 4's ``SessionRegistry`` / ``SessionActor``
(PoEAA: parse the request, call the actor, serialise the reply). No business
policy lives here; the state machine owns Run semantics.

Endpoints (contract §5):

- ``GET  /health``                     liveness, no auth
- ``POST /sessions/{id}/messages``     enqueue + stream this Run's SSE
- ``POST /sessions/{id}/stop``         interrupt the active Run
- ``GET  /sessions``                   list_sessions projection
- ``GET  /sessions/{id}/messages``     get_session_messages projection
- ``POST /sessions/{id}/close``        disconnect the client (keeps files)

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
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from aiohttp import web

from core.agent_sdk.application.contracts import SendMessageCommand, SseEvent, StopCommand
from core.agent_sdk.application.runner.message_projection import project_messages, project_sessions

# Terminal event names that end a Run's SSE stream (§3.4).
_TERMINAL_EVENTS = frozenset({"message_end", "error"})

_TOKEN_KEY = web.AppKey("runner_token", str)
_REGISTRY_KEY = web.AppKey("session_registry", object)
_READER_KEY = web.AppKey("session_reader", object)
_PING_KEY = web.AppKey("ping_interval", float)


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


class _ActorLike(Protocol):
    async def enqueue(self, command: SendMessageCommand | StopCommand) -> None: ...
    def events(self) -> AsyncIterator[SseEvent]: ...
    async def stop(self) -> None: ...
    async def close(self) -> None: ...


class _RegistryLike(Protocol):
    async def get_or_create(self, session_id: str) -> _ActorLike: ...
    def get(self, session_id: str) -> _ActorLike | None: ...
    async def close(self, session_id: str) -> None: ...


_Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@web.middleware
async def _bearer_auth_middleware(request: web.Request, handler: _Handler):
    """Reject any non-``/health`` request without the exact Bearer token (401)."""
    if request.path != "/health":
        expected = request.app[_TOKEN_KEY]
        provided = request.headers.get("Authorization", "")
        if provided != f"Bearer {expected}":
            raise web.HTTPUnauthorized(text=json.dumps({"code": "unauthorized"}), content_type="application/json")
    return await handler(request)


async def _health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _post_messages(request: web.Request) -> web.StreamResponse:
    """Enqueue the message and stream only its Run's SSE events until terminal."""
    session_id = request.match_info["session_id"]
    body = await request.json()
    command = SendMessageCommand.model_validate(body)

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

    # Subscribe to the event stream BEFORE enqueuing so no event is missed.
    events = actor.events()
    await actor.enqueue(command)
    await _pump_run_events(response, events, ping_interval)
    await response.write_eof()
    return response


async def _pump_run_events(response: web.StreamResponse, events: AsyncIterator[SseEvent], ping_interval: float) -> None:
    """Forward one Run's events (by run_id from message_accepted) until terminal."""
    run_id: str | None = None
    event_iter = events.__aiter__()
    while True:
        try:
            event = await asyncio.wait_for(event_iter.__anext__(), timeout=ping_interval)
        except TimeoutError:
            await response.write(b": ping\n\n")
            continue
        except StopAsyncIteration:
            return

        # Bind to the Run this request started; ignore events from other Runs.
        if run_id is None and event.event == "message_accepted":
            run_id = event.run_id
        if run_id is not None and event.run_id is not None and event.run_id != run_id:
            continue

        await _write_event(response, event)
        if event.event in _TERMINAL_EVENTS and event.run_id == run_id:
            return


async def _write_event(response: web.StreamResponse, event: SseEvent) -> None:
    payload = json.dumps(event.to_wire(), ensure_ascii=False)
    await response.write(f"data: {payload}\n\n".encode())


async def _post_stop(request: web.Request) -> web.Response:
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    actor = registry.get(session_id)
    if actor is not None:
        await actor.stop()
    return web.json_response({"accepted": True})


async def _post_close(request: web.Request) -> web.Response:
    session_id = request.match_info["session_id"]
    registry: _RegistryLike = request.app[_REGISTRY_KEY]
    await registry.close(session_id)
    return web.json_response({"closed": True})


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
    app.router.add_post("/sessions/{session_id}/messages", _post_messages)
    app.router.add_post("/sessions/{session_id}/stop", _post_stop)
    app.router.add_post("/sessions/{session_id}/close", _post_close)
    app.router.add_get("/sessions", _get_sessions)
    app.router.add_get("/sessions/{session_id}/messages", _get_session_messages)
    return app

"""Contract tests for the Agent Runner HTTP surface (Task 6, contract §5).

The surface is an aiohttp app serving one App container's Runner endpoints on
:8080. Tests drive it through ``aiohttp.test_utils`` against a fake
``SessionRegistry`` / ``SessionActor`` and a fake session reader — no real SDK,
subprocess, or sleep. Every assertion is deterministic: the fake actor emits a
controllable sequence of :class:`SseEvent` values and the test reads the SSE
body directly.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator

from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.application.attachments.content import AttachmentContent
from core.agent_sdk.application.contracts import SseEvent
from core.agent_sdk.application.runner.app_event_bus import AppRuntimeEvent, InProcessAppEventBus
from core.agent_sdk.application.runner.http_surface import SessionReader, create_runner_app

TOKEN = "test-bearer-token"


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN}"}


class FakeActor:
    """Stand-in for SessionActor: records commands and replays canned events."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.enqueued: list[object] = []
        self.control_error: Exception | None = None
        self.stop_calls = 0
        self.stop_error: Exception | None = None
        self.close_calls = 0
        self.resolved: list[object] = []
        self.resolve_error: Exception | None = None
        self._events: list[SseEvent] = []
        self._run_id = "run-1"

    def script_run(self, run_id: str = "run-1", *, texts: list[str] | None = None) -> None:
        """Queue message_accepted -> message deltas -> message_end for one run."""
        self._run_id = run_id
        self._events.append(
            SseEvent(
                event="message_accepted",
                session_id=self.session_id,
                run_id=run_id,
                sequence=len(self._events),
                payload={"client_message_id": "cmid"},
            )
        )
        for text in texts or ["hi"]:
            self._events.append(
                SseEvent(
                    event="message",
                    session_id=self.session_id,
                    run_id=run_id,
                    sequence=len(self._events),
                    payload={"answer": text},
                )
            )
        self._events.append(
            SseEvent(
                event="message_end",
                session_id=self.session_id,
                run_id=run_id,
                sequence=len(self._events),
                payload={"code": "completed"},
            )
        )

    async def enqueue(self, command: object) -> None:
        self.enqueued.append(command)

    async def start_run(self, command: object):
        from core.agent_sdk.application.contracts import RunExecution

        self.enqueued.append(command)
        return RunExecution(run_id=self._run_id, events=self.events())

    async def execute_control(self, command: object) -> None:
        self.enqueued.append(command)
        if self.control_error is not None:
            raise self.control_error

    async def resolve_interaction(self, command: object) -> None:
        if self.resolve_error is not None:
            raise self.resolve_error
        self.resolved.append(command)

    def events(self, ping_interval: float | None = None) -> AsyncGenerator[SseEvent, None]:
        async def _gen() -> AsyncGenerator[SseEvent, None]:
            for event in self._events:
                yield event

        return _gen()

    async def stop(self, run_id: str | None = None) -> None:
        self.stop_calls += 1
        self.stop_run_id = run_id
        if self.stop_error is not None:
            raise self.stop_error

    async def close(self) -> None:
        self.close_calls += 1


class FakeRegistry:
    """Stand-in for SessionRegistry with the get_or_create/get/close surface."""

    def __init__(self) -> None:
        self.actors: dict[str, FakeActor] = {}
        self.instructions: dict[str, str | None] = {}
        self.drain_calls: list[float] = []
        self.drained_count = 0
        self.app_events = InProcessAppEventBus()

    def note_trigger_instruction(self, session_id: str, instruction: str | None) -> None:
        self.instructions[session_id] = instruction

    async def get_or_create(self, session_id: str) -> FakeActor:
        actor = self.actors.get(session_id)
        if actor is None:
            actor = FakeActor(session_id)
            self.actors[session_id] = actor
        return actor

    def get(self, session_id: str) -> FakeActor | None:
        return self.actors.get(session_id)

    async def close(self, session_id: str) -> None:
        actor = self.actors.get(session_id)
        if actor is not None:
            await actor.close()

    async def reap_idle(self) -> int:
        return 0

    async def drain_all(self, timeout: float) -> int:
        self.drain_calls.append(timeout)
        return self.drained_count


class FakeSessionReader:
    """Stand-in SessionReader returning already-projected rows."""

    def __init__(self) -> None:
        self.sessions = [{"session_id": "s1", "title": "Chat", "updated_at": 10}]
        self.messages = {"s1": [{"id": "u-1", "role": "user", "content": "hi"}]}

    async def list_sessions(self) -> list[dict]:
        return self.sessions

    async def get_session_messages(self, session_id: str) -> list[dict]:
        return self.messages.get(session_id, [])

    async def get_attachment_content(self, session_id: str, message_uuid: str, block_index: int) -> AttachmentContent:
        assert (session_id, message_uuid, block_index) == ("s1", "u-1", 2)
        return AttachmentContent(
            content=b"image-bytes",
            media_type="image/png",
            name="safe image.png",
            previewable=True,
        )


def _make_client(loop: asyncio.AbstractEventLoop, *, registry=None, reader=None) -> tuple[TestClient, FakeRegistry]:
    registry = registry or FakeRegistry()
    reader = reader or FakeSessionReader()
    app = create_runner_app(registry=registry, token=TOKEN, session_reader=reader, ping_interval=0.05)
    client = TestClient(TestServer(app), loop=loop)
    return client, registry


async def _read_sse_events(resp, limit: int) -> list[dict]:
    """Read up to ``limit`` JSON SSE events (ignoring ``: ping`` comments)."""
    events: list[dict] = []
    async for raw in resp.content:
        line = raw.decode().strip()
        if not line or line.startswith(":"):
            continue
        if line.startswith("data:"):
            events.append(json.loads(line[len("data:") :].strip()))
            if len(events) >= limit:
                break
    return events


# --- health ------------------------------------------------------------------


def test_health_needs_no_auth_and_returns_ok() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            resp = await client.get("/health")
            assert resp.status == 200
            body = await resp.json()
            assert body["status"] == "ok"
        finally:
            await client.close()

    asyncio.run(run())


# --- bearer auth + SSE first event (plan Step 1, verbatim semantics) ---------


def test_messages_requires_token_and_injects() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            # missing token -> 401
            r = await client.post("/sessions/s1/messages", json=_msg(), headers={})
            assert r.status == 401

            # wrong token -> 401
            r = await client.post("/sessions/s1/messages", json=_msg(), headers={"Authorization": "Bearer nope"})
            assert r.status == 401

            # valid token -> 200 JSON accepted (injection only; events flow on the
            # session-level events channel, not on this response).
            r = await client.post("/sessions/s1/messages", json=_msg(), headers=_auth())
            assert r.status == 200
            assert (await r.json())["accepted"] is True
            # the command reached the actor
            actor = registry.get("s1")
            assert actor is not None
            assert len(actor.enqueued) == 1
        finally:
            await client.close()

    asyncio.run(run())


def _msg() -> dict:
    return {"client_message_id": "cmid", "text": "hi", "files": []}


def test_runs_endpoint_streams_only_started_run_and_exposes_run_id() -> None:
    async def run() -> None:
        client, registry = _make_client(asyncio.get_running_loop())
        actor = await registry.get_or_create("s1")
        actor.script_run(run_id="service-run", texts=["Hel", "lo"])
        await client.start_server()
        try:
            response = await client.post("/sessions/s1/runs", json=_msg(), headers=_auth())
            assert response.status == 200
            assert response.headers["X-Run-ID"] == "service-run"
            events = await _read_sse_events(response, limit=4)
            assert [event["event"] for event in events] == [
                "message_accepted",
                "message",
                "message",
                "message_end",
            ]
            assert all(event["run_id"] == "service-run" for event in events)
            assert registry.instructions["s1"] is None
        finally:
            await client.close()

    asyncio.run(run())


def test_runs_endpoint_maps_busy_to_stable_conflict() -> None:
    from core.agent_sdk.application.runner.session_actor import SessionBusyError

    class BusyActor(FakeActor):
        async def start_run(self, command: object):
            raise SessionBusyError("session already has an active service run")

    async def run() -> None:
        registry = FakeRegistry()
        registry.actors["s1"] = BusyActor("s1")
        client, _ = _make_client(asyncio.get_running_loop(), registry=registry)
        await client.start_server()
        try:
            response = await client.post("/sessions/s1/runs", json=_msg(), headers=_auth())
            assert response.status == 409
            assert (await response.json())["code"] == "session_busy"
        finally:
            await client.close()

    asyncio.run(run())


def test_runs_endpoint_maps_runtime_control_rejection_to_stable_conflict() -> None:
    """closed-but-registered actor(ephemeral 回收竞态)→ 409 runtime_control_rejected,
    不再是 500 —— 调用方按稳定错误码重试。"""
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    class ClosedActor(FakeActor):
        async def start_run(self, command: object):
            raise RuntimeControlError("runtime session is closed")

    async def run() -> None:
        registry = FakeRegistry()
        registry.actors["s1"] = ClosedActor("s1")
        client, _ = _make_client(asyncio.get_running_loop(), registry=registry)
        await client.start_server()
        try:
            response = await client.post("/sessions/s1/runs", json=_msg(), headers=_auth())
            assert response.status == 409
            body = await response.json()
            assert body["code"] == "runtime_control_rejected"
            assert "closed" in body["message"]
        finally:
            await client.close()

    asyncio.run(run())


def test_drain_requires_token_and_returns_count() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        registry.drained_count = 2
        await client.start_server()
        try:
            # missing token -> 401
            r = await client.post("/drain", json={"timeout": 3.0}, headers={})
            assert r.status == 401

            # valid token -> drains every session, echoes the clean-drain count
            r = await client.post("/drain", json={"timeout": 3.0}, headers=_auth())
            assert r.status == 200
            assert (await r.json())["drained"] == 2
            assert registry.drain_calls == [3.0]
        finally:
            await client.close()

    asyncio.run(run())


def test_drain_defaults_timeout_when_body_absent() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            r = await client.post("/drain", headers=_auth())
            assert r.status == 200
            # The default drain budget (5s) is applied when no timeout is given.
            assert registry.drain_calls == [5.0]
        finally:
            await client.close()

    asyncio.run(run())


def test_events_channel_streams_full_session_until_close() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            # missing token -> 401
            r = await client.get("/sessions/s1/events", headers={})
            assert r.status == 401

            # The actor replays a canned run on its broadcast stream; the events
            # channel forwards every event (no per-run filtering) as SSE.
            actor = await registry.get_or_create("s1")
            actor.script_run(texts=["Hel", "lo"])
            r = await client.get("/sessions/s1/events", headers=_auth())
            assert r.headers["content-type"].startswith("text/event-stream")
            events = await _read_sse_events(r, limit=4)
            names = [e["event"] for e in events]
            assert names == ["message_accepted", "message", "message", "message_end"]
            answers = "".join(e.get("answer", "") for e in events if e["event"] == "message")
            assert answers == "Hello"
        finally:
            await client.close()

    asyncio.run(run())


# --- app-events (阶段 C: app-scoped invalidation SSE) -------------------------


async def _read_sse_line(resp, *, timeout: float = 1.0) -> str:
    """Read the next non-empty SSE line (``data: ...`` or ``: ping``).

    Bounded by ``asyncio.wait_for`` so a heartbeat/push regression fails fast
    instead of hanging the test until pytest's global timeout.
    """

    async def _read() -> str:
        async for raw in resp.content:
            for line in raw.decode().splitlines():
                line = line.strip()
                if line:
                    return line
        raise AssertionError("stream closed before any SSE line")

    return await asyncio.wait_for(_read(), timeout=timeout)


def test_app_events_delivers_invalidation_envelope_without_state_and_requires_token() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            # missing token -> 401
            r = await client.get("/app-events", headers={})
            assert r.status == 401

            r = await client.get("/app-events", headers=_auth())
            assert r.headers["content-type"].startswith("text/event-stream")

            # wait until the handler has subscribed before emitting
            for _ in range(200):
                if registry.app_events.subscriber_count == 1:
                    break
                await asyncio.sleep(0.01)
            assert registry.app_events.subscriber_count == 1

            registry.app_events.emit(
                AppRuntimeEvent(
                    type="session_run_state_changed",
                    app_id="app-1",
                    tenant_id="tenant-1",
                    role="preview",
                    session_id="s1",
                    seq=registry.app_events.next_seq(),
                )
            )
            line = await _read_sse_line(r)
            assert line.startswith("data: ")
            payload = json.loads(line[len("data: ") :])
            assert payload["type"] == "session_run_state_changed"
            assert payload["app_id"] == "app-1"
            assert payload["session_id"] == "s1"
            assert payload["seq"] == 1
            # pure invalidation: no `state` field (D3)
            assert "state" not in payload
        finally:
            await client.close()

    asyncio.run(run())


def test_app_events_heartbeats_while_idle_and_unsubscribes_on_disconnect() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            r = await client.get("/app-events", headers=_auth())
            for _ in range(200):
                if registry.app_events.subscriber_count == 1:
                    break
                await asyncio.sleep(0.01)
            assert registry.app_events.subscriber_count == 1

            # idle -> a ``: ping`` comment arrives (ping_interval=0.05)
            line = await _read_sse_line(r)
            assert line.startswith(": ping")
        finally:
            await client.close()
            # disconnect tears the subscription down (no leaked queue)
            for _ in range(200):
                if registry.app_events.subscriber_count == 0:
                    break
                await asyncio.sleep(0.01)
            assert registry.app_events.subscriber_count == 0

    asyncio.run(run())


# --- stop / close / list / get ----------------------------------------------


def test_stop_requires_token_and_enqueues_stop() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            r = await client.post("/sessions/s1/stop", json={"client_message_id": "c"}, headers={})
            assert r.status == 401

            # a real Stop targets a Session that already has an active actor
            await registry.get_or_create("s1")
            r = await client.post("/sessions/s1/stop", json={"client_message_id": "c"}, headers=_auth())
            assert r.status == 200
            assert (await r.json())["accepted"] is True
            actor = registry.get("s1")
            assert actor is not None
            assert actor.stop_calls == 1
        finally:
            await client.close()

    asyncio.run(run())


def test_targeted_stop_passes_run_id_to_actor() -> None:
    async def run() -> None:
        client, registry = _make_client(asyncio.get_running_loop())
        await registry.get_or_create("s1")
        await client.start_server()
        try:
            response = await client.post(
                "/sessions/s1/stop",
                json={"client_message_id": "c", "run_id": "run-target"},
                headers=_auth(),
            )
            assert response.status == 200
            actor = registry.get("s1")
            assert actor is not None
            assert actor.stop_run_id == "run-target"
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_maps_unavailable_writer_to_runtime_control_conflict() -> None:
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    async def run() -> None:
        client, registry = _make_client(asyncio.get_running_loop())
        actor = await registry.get_or_create("s1")
        actor.stop_error = RuntimeControlError("runtime command writer is unavailable")
        await client.start_server()
        try:
            response = await client.post("/sessions/s1/stop", json={"client_message_id": "c"}, headers=_auth())
            assert response.status == 409
            assert (await response.json())["code"] == "runtime_control_rejected"
        finally:
            await client.close()

    asyncio.run(run())


def test_messages_map_closing_actor_to_runtime_control_conflict() -> None:
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    async def run() -> None:
        client, registry = _make_client(asyncio.get_running_loop())
        actor = await registry.get_or_create("s1")

        async def reject_message(_command) -> None:
            raise RuntimeControlError("runtime session is closing")

        actor.enqueue = reject_message  # type: ignore[method-assign]
        await client.start_server()
        try:
            response = await client.post(
                "/sessions/s1/messages",
                json={"client_message_id": "c", "text": "queued", "files": []},
                headers=_auth(),
            )
            assert response.status == 409
            assert (await response.json())["code"] == "runtime_control_rejected"
        finally:
            await client.close()

    asyncio.run(run())


def test_close_disconnects_without_deleting() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            await registry.get_or_create("s1")
            r = await client.post("/sessions/s1/close", headers=_auth())
            assert r.status == 200
            assert (await r.json())["closed"] is True
            assert registry.actors["s1"].close_calls == 1
        finally:
            await client.close()

    asyncio.run(run())


def test_list_sessions_projects_reader_rows() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            r = await client.get("/sessions", headers=_auth())
            assert r.status == 200
            rows = await r.json()
            assert rows[0]["session_id"] == "s1"
            assert rows[0]["title"] == "Chat"
        finally:
            await client.close()

    asyncio.run(run())


def test_get_session_messages_projects_to_message_views() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            r = await client.get("/sessions/s1/messages", headers=_auth())
            assert r.status == 200
            views = await r.json()
            assert views[0]["id"] == "u-1"
            assert views[0]["role"] == "user"
        finally:
            await client.close()

    asyncio.run(run())


def test_get_attachment_content_uses_message_uuid_and_original_block_index() -> None:
    async def run() -> None:
        client, _ = _make_client(asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await client.get(
                "/sessions/s1/messages/u-1/attachments/2/content",
                headers=_auth(),
            )
            assert response.status == 200
            assert await response.read() == b"image-bytes"
            assert response.headers["Content-Type"] == "image/png"
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert response.headers["Content-Disposition"].startswith("inline;")

            download = await client.get(
                "/sessions/s1/messages/u-1/attachments/2/content?download=true",
                headers=_auth(),
            )
            assert download.headers["Content-Disposition"].startswith("attachment;")
            assert "filename*=UTF-8''safe%20image.png" in download.headers["Content-Disposition"]
        finally:
            await client.close()

    asyncio.run(run())


def test_list_sessions_requires_token() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            r = await client.get("/sessions", headers={})
            assert r.status == 401
        finally:
            await client.close()

    asyncio.run(run())


# --- SessionReader is a runtime-checkable Protocol (application-layer, no SDK)-


def test_session_reader_protocol_is_structural() -> None:
    assert isinstance(FakeSessionReader(), SessionReader)


# --- entrypoint composition (agent_runner) ----------------------------------


def test_entrypoint_build_app_requires_token(monkeypatch) -> None:
    import pytest

    from entrypoints import agent_runner

    monkeypatch.delenv("AGENT_RUNNER_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        agent_runner.build_app()


def test_entrypoint_build_app_wires_surface(monkeypatch) -> None:
    from aiohttp import web

    from entrypoints import agent_runner

    monkeypatch.setenv("AGENT_RUNNER_TOKEN", "tok")
    monkeypatch.setenv("AGENT_RUNNER_WORKSPACE", "/app-data/workspace")
    app = agent_runner.build_app()
    assert isinstance(app, web.Application)
    # the six Runner routes are registered
    paths = {(r.method, r.resource.canonical) for r in app.router.routes()}
    assert ("GET", "/health") in paths
    assert ("POST", "/sessions/{session_id}/messages") in paths
    assert ("GET", "/sessions/{session_id}/events") in paths
    assert ("GET", "/sessions") in paths


def test_entrypoint_cleanup_drains_registry_after_stopping_reaper(monkeypatch) -> None:
    from entrypoints import agent_runner

    monkeypatch.setenv("AGENT_RUNNER_TOKEN", "tok")
    calls = []

    async def stop_reaper(_self) -> None:
        calls.append("stop_reaper")

    async def close_all(_self) -> None:
        calls.append("close_all")

    monkeypatch.setattr(agent_runner.SessionRegistry, "stop_reclaim_scheduler", stop_reaper)
    monkeypatch.setattr(agent_runner.SessionRegistry, "close_all", close_all)

    async def run() -> None:
        app = agent_runner.build_app()
        for cleanup in app.on_cleanup:
            await cleanup(app)
        assert calls == ["stop_reaper", "close_all"]

    asyncio.run(run())


# --- HITL: resolve interaction + runtime control endpoints -------------------


def test_resolve_interaction_requires_token_and_calls_actor() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            body = {"kind": "tool_permission", "behavior": "allow"}
            r = await client.post("/sessions/s1/interactions/ir-1/resolve", json=body, headers={})
            assert r.status == 401

            await registry.get_or_create("s1")
            r = await client.post("/sessions/s1/interactions/ir-1/resolve", json=body, headers=_auth())
            assert r.status == 200
            assert (await r.json())["request_id"] == "ir-1"
            actor = registry.get("s1")
            assert actor is not None
            assert len(actor.resolved) == 1
            assert actor.resolved[0].request_id == "ir-1"
            assert actor.resolved[0].behavior == "allow"

            plan_body = {
                "kind": "exit_plan",
                "behavior": "allow",
                "permission_mode": "acceptEdits",
            }
            r = await client.post("/sessions/s1/interactions/ir-2/resolve", json=plan_body, headers=_auth())
            assert r.status == 200
            assert actor.resolved[1].permission_mode == "acceptEdits"
        finally:
            await client.close()

    asyncio.run(run())


def test_resolve_interaction_unknown_session_is_404() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            body = {"kind": "tool_permission", "behavior": "allow"}
            r = await client.post("/sessions/ghost/interactions/ir-1/resolve", json=body, headers=_auth())
            assert r.status == 404
            assert (await r.json())["code"] == "interaction_not_found"
        finally:
            await client.close()

    asyncio.run(run())


def test_resolve_interaction_already_resolved_is_409() -> None:
    from core.agent_sdk.application.runner.interaction_broker import InteractionAlreadyResolvedError

    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            actor = await registry.get_or_create("s1")
            actor.resolve_error = InteractionAlreadyResolvedError("ir-1")
            body = {"kind": "tool_permission", "behavior": "allow"}
            r = await client.post("/sessions/s1/interactions/ir-1/resolve", json=body, headers=_auth())
            assert r.status == 409
            assert (await r.json())["code"] == "interaction_already_resolved"
        finally:
            await client.close()

    asyncio.run(run())


def test_set_permission_mode_enqueues_control_command() -> None:
    from core.agent_sdk.application.contracts import SetPermissionModeCommand

    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            body = {"client_request_id": "c1", "mode": "acceptEdits"}
            r = await client.post("/sessions/s1/runtime/permission-mode", json=body, headers={})
            assert r.status == 401

            r = await client.post("/sessions/s1/runtime/permission-mode", json=body, headers=_auth())
            assert r.status == 200
            actor = registry.get("s1")
            assert actor is not None
            assert any(isinstance(c, SetPermissionModeCommand) and c.mode == "acceptEdits" for c in actor.enqueued)
        finally:
            await client.close()

    asyncio.run(run())


def test_set_permission_mode_reports_runtime_rejection() -> None:
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            actor = await registry.get_or_create("s1")
            actor.control_error = RuntimeControlError("writer unavailable")
            body = {"client_request_id": "c1", "mode": "acceptEdits"}
            response = await client.post("/sessions/s1/runtime/permission-mode", json=body, headers=_auth())
            assert response.status == 409
            assert (await response.json())["code"] == "runtime_control_rejected"
        finally:
            await client.close()

    asyncio.run(run())


def test_set_permission_mode_rejects_unknown_mode() -> None:
    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, _ = _make_client(loop)
        await client.start_server()
        try:
            body = {"client_request_id": "c1", "mode": "dontAsk"}
            r = await client.post("/sessions/s1/runtime/permission-mode", json=body, headers=_auth())
            assert r.status == 422
        finally:
            await client.close()

    asyncio.run(run())


def test_set_model_enqueues_control_command() -> None:
    from core.agent_sdk.application.contracts import SetModelCommand

    async def run() -> None:
        loop = asyncio.get_running_loop()
        client, registry = _make_client(loop)
        await client.start_server()
        try:
            body = {"client_request_id": "c1", "model": "claude-opus-5"}
            r = await client.post("/sessions/s1/runtime/model", json=body, headers=_auth())
            assert r.status == 200
            actor = registry.get("s1")
            assert actor is not None
            assert any(isinstance(c, SetModelCommand) and c.model == "claude-opus-5" for c in actor.enqueued)
        finally:
            await client.close()

    asyncio.run(run())

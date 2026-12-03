"""SessionActor state-machine contract tests (Task 4, architecture §6.2/§6.3).

Everything runs on a deterministic in-memory fake runtime — no real
``claude_agent_sdk``, no sleeps. The fake exposes controllable ``emit_*`` hooks
and observable counters (``output_reader_count``, ``send_calls``,
``interrupt_calls``) so every concurrency guarantee is asserted explicitly.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest

from core.agent_sdk.application.contracts import (
    ExecuteRunCommand,
    RunExecutionPolicy,
    RuntimeAttachment,
    SendMessageCommand,
    SetModelCommand,
    SetPermissionModeCommand,
    SseEvent,
    StopCommand,
)
from core.agent_sdk.application.runner.knowledge_inject import KnowledgeInjectOutcome, KnowledgeInjectStatus
from core.agent_sdk.application.runner.message_projection import project_messages, project_sessions
from core.agent_sdk.application.runner.sdk_runtime_port import (
    SdkMessage,
    SdkResult,
    SdkSystemNotice,
    SdkTextDelta,
    SdkThinkingDelta,
    SdkToolEvent,
)
from core.agent_sdk.application.runner.session_actor import _PING, RuntimeControlError, SessionActor
from core.agent_sdk.application.runner.session_registry import SessionRegistry


class FakeRuntimeSession:
    """A controllable single-session SDK channel.

    ``messages()`` yields from one queue and refuses to be opened twice, so the
    actor's "one output reader per Session" invariant is directly observable via
    ``output_reader_count``.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[SdkMessage | object] = asyncio.Queue()
        self._closed = object()
        self.output_reader_count = 0
        self.send_calls: list[str] = []
        self.send_error: Exception | None = None
        self.abort_calls = 0
        self.abort_error: Exception | None = None
        self.disconnect_block = False
        self.disconnect_started = asyncio.Event()
        self.disconnect_release = asyncio.Event()
        self.interrupt_calls = 0
        self.interrupt_error: Exception | None = None
        self.interrupt_block = False
        self.disconnect_calls = 0
        self.disconnect_error: Exception | None = None
        self.permission_mode_calls: list[str] = []
        self.permission_mode_error: Exception | None = None
        self.disallowed_tool_calls: list[frozenset[str]] = []
        self.disallowed_tools_block = asyncio.Event()
        self.model_calls: list[str | None] = []
        self.user_messages: deque[dict] = deque()

    async def send(self, user_input) -> None:
        self.send_calls.append(user_input if isinstance(user_input, str) else user_input.text)
        if self.send_error is not None:
            raise self.send_error

    async def current_user_message(self):
        row = self.user_messages.popleft() if self.user_messages else None
        return project_messages([row])[0] if row is not None else None

    def messages(self) -> AsyncIterator[SdkMessage]:
        self.output_reader_count += 1

        async def _gen() -> AsyncIterator[SdkMessage]:
            while True:
                item = await self._queue.get()
                if item is self._closed:
                    return
                assert isinstance(item, (SdkTextDelta, SdkThinkingDelta, SdkToolEvent, SdkResult, SdkSystemNotice))
                yield item

        return _gen()

    async def interrupt(self) -> None:
        self.interrupt_calls += 1
        if self.interrupt_block:
            await asyncio.Future()
        if self.interrupt_error is not None:
            raise self.interrupt_error

    async def set_permission_mode(self, mode: str) -> None:
        self.permission_mode_calls.append(mode)
        if self.permission_mode_error is not None:
            raise self.permission_mode_error

    async def set_disallowed_tools(self, tools: frozenset[str]) -> None:
        self.disallowed_tool_calls.append(tools)
        if self.disallowed_tools_block.is_set():
            await asyncio.Future()

    async def set_model(self, model: str | None) -> None:
        self.model_calls.append(model)

    async def abort(self) -> None:
        self.abort_calls += 1
        if self.abort_error is not None:
            raise self.abort_error

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        self.disconnect_started.set()
        if self.disconnect_block:
            await self.disconnect_release.wait()
        if self.disconnect_error is not None:
            raise self.disconnect_error

    # -- test-side emit hooks -------------------------------------------------
    async def emit_text(
        self,
        text: str,
        *,
        uuid: str | None = None,
        message_id: str | None = None,
        parent_tool_use_id: str | None = None,
    ) -> None:
        await self._queue.put(
            SdkTextDelta(
                text=text,
                uuid=uuid,
                sdk_session_id="sdk-123",
                message_id=message_id,
                parent_tool_use_id=parent_tool_use_id,
            )
        )

    async def emit_thinking(
        self,
        text: str,
        *,
        message_id: str | None = None,
        parent_tool_use_id: str | None = None,
    ) -> None:
        await self._queue.put(
            SdkThinkingDelta(
                text=text,
                sdk_session_id="sdk-123",
                message_id=message_id,
                parent_tool_use_id=parent_tool_use_id,
            )
        )

    async def emit_tool(
        self,
        tool_use_id: str,
        name: str = "Read",
        *,
        message_id: str | None = None,
        parent_tool_use_id: str | None = None,
    ) -> None:
        await self._queue.put(
            SdkToolEvent(
                kind="tool_use",
                tool_use_id=tool_use_id,
                name=name,
                sdk_session_id="sdk-123",
                message_id=message_id,
                parent_tool_use_id=parent_tool_use_id,
            )
        )

    async def emit_tool_result(self, tool_use_id: str, *, is_error: bool = False, text: str = "ok") -> None:
        await self._queue.put(
            SdkToolEvent(
                kind="tool_result",
                tool_use_id=tool_use_id,
                name="",
                payload={"content": [{"type": "text", "text": text}], "is_error": is_error},
                sdk_session_id="sdk-123",
            )
        )

    async def emit_progress(self, tool_use_id: str, bytes_written: int, bytes_total: int | None = None) -> None:
        await self._queue.put(
            SdkToolEvent(
                kind="tool_progress",
                tool_use_id=tool_use_id,
                payload={"bytes_written": bytes_written, "bytes_total": bytes_total},
                sdk_session_id="sdk-123",
            )
        )

    async def emit_success_result(self, text: str = "", *, origin_kind: str | None = None) -> None:
        await self._queue.put(
            SdkResult(
                status="success",
                origin_kind=origin_kind,
                result_text=text,
                metadata={"model": "opus"},
                sdk_session_id="sdk-123",
            )
        )

    async def emit_aborted_result(self) -> None:
        await self._queue.put(SdkResult(status="aborted", sdk_session_id="sdk-123"))

    async def emit_failed_result(self) -> None:
        await self._queue.put(
            SdkResult(
                status="failed",
                result_text="request failed",
                metadata={"api_error_status": 503},
                sdk_session_id="sdk-123",
            )
        )

    async def emit_system(self, system_type: str, data: dict | None = None) -> None:
        await self._queue.put(SdkSystemNotice(system_type=system_type, data=data or {}, sdk_session_id="sdk-123"))

    async def close_stream(self) -> None:
        await self._queue.put(self._closed)


class FakeRuntimePort:
    """Opens exactly one :class:`FakeRuntimeSession` and remembers it."""

    def __init__(self) -> None:
        self.session = FakeRuntimeSession()
        self.open_calls = 0
        self.permission_handler = None
        self.opened_options: list[object] = []
        self.knowledge = KnowledgeInjectOutcome.skipped()

    async def open(self, session_id: str, options: object, permission_handler=None):
        self.open_calls += 1
        self.opened_options.append(options)
        self.permission_handler = permission_handler
        return self.session, self.knowledge


class ActorHarness:
    """Drives a SessionActor against a FakeRuntimeSession deterministically.

    ``collect`` pumps the actor's event stream until each in-flight Run has
    reached a terminal event, then closes the underlying stream so the reader
    task can finish.
    """

    def __init__(self, *, completion_callback=None, close_callback=None, app_event_emitter=None) -> None:
        self.port = FakeRuntimePort()
        self.actor = SessionActor(
            session_id="sess-1",
            runtime=self.port,
            options=None,
            completion_callback=completion_callback,
            close_callback=close_callback,
            app_event_emitter=app_event_emitter,
        )
        self._events: list[SseEvent] = []
        self._consumer: asyncio.Task[None] | None = None

    @property
    def runtime(self) -> FakeRuntimeSession:
        return self.port.session

    async def start(self) -> None:
        await self.actor.start()

        async def _consume() -> None:
            async for event in self.actor.events():
                self._events.append(event)

        self._consumer = asyncio.create_task(_consume())
        # Broadcast model: the subscriber must be registered (events() entered)
        # before any event is emitted, or the first frames fan out to an empty
        # subscriber set. Yield until the consumer task has subscribed. Mirrors
        # the real surface's "subscribe BEFORE enqueue" ordering.
        for _ in range(5):
            await asyncio.sleep(0)
            if self.actor.subscriber_count > 0:
                break

    async def enqueue(self, command: SendMessageCommand | StopCommand) -> None:
        await self.actor.enqueue(command)
        await asyncio.sleep(0)  # let the writer coroutine pick it up

    async def drain(self) -> None:
        """Yield control so queued work and emitted messages are processed."""
        for _ in range(20):
            await asyncio.sleep(0)

    async def collect(self) -> list[SseEvent]:
        await self.drain()
        await self.actor.close()
        if self._consumer is not None:
            await self._consumer
        return list(self._events)


def user_msg(text: str, client_message_id: str = "cmid") -> SendMessageCommand:
    return SendMessageCommand(client_message_id=client_message_id, text=text)


def attachment_msg(text: str, client_message_id: str) -> SendMessageCommand:
    return SendMessageCommand(
        client_message_id=client_message_id,
        text=text,
        tenant_id="tenant-1",
        claim_id=f"claim-{client_message_id}",
        attachments=[
            RuntimeAttachment(
                upload_id=f"upload-{client_message_id}",
                relative_path="attachments/data.txt",
                original_name="data.txt",
                kind="text",
                media_type="text/plain",
                size=1,
                sha256="a" * 64,
            )
        ],
    )


def stop(client_message_id: str = "stop-cmid") -> StopCommand:
    return StopCommand(client_message_id=client_message_id)


def text_of(events: list[SseEvent]) -> str:
    return "".join(e.payload.get("answer", "") for e in events if e.event == "message")


def terminal_codes(events: list[SseEvent]) -> list[str]:
    codes: list[str] = []
    for e in events:
        if e.event == "message_end":
            codes.append(e.payload.get("code", "completed"))
        elif e.event == "error":
            codes.append(e.payload.get("code", "error"))
    return codes


# --- the mandatory scenario (plan Step 1) -----------------------------------


def test_stop_drains_then_session_continues() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first"))
        await h.runtime.emit_text("visible")
        await h.drain()

        await h.enqueue(stop())
        await h.runtime.emit_text("late")  # old-Run output after Stop -> dropped
        await h.runtime.emit_aborted_result()
        await h.drain()

        await h.enqueue(user_msg("second"))
        await h.runtime.emit_success_result("done")

        events = await h.collect()

        assert "visible" in text_of(events)
        assert "late" not in text_of(events)
        assert terminal_codes(events) == ["agent_stopped", "completed"]
        assert h.runtime.output_reader_count == 1

    asyncio.run(run())


def test_accepted_snapshot_exposes_only_display_attachment_metadata() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        command = SendMessageCommand(
            client_message_id="client-attachment",
            text="look",
            tenant_id="tenant-secret",
            claim_id="claim-secret",
            attachments=[
                RuntimeAttachment(
                    upload_id="upload-secret",
                    relative_path="private/claim/file.png",
                    original_name="photo.png",
                    kind="image",
                    media_type="image/png",
                    size=12,
                    sha256="secret-hash",
                    width=2,
                    height=3,
                )
            ],
        )

        await h.enqueue(command)
        await h.drain()
        accepted = next(event for event in h._events if event.event == "message_accepted")
        serialized = str(accepted.payload)
        assert accepted.payload["message"]["attachments"] == [
            {
                "kind": "image",
                "name": "photo.png",
                "original_name": "photo.png",
                "media_type": "image/png",
                "size": 12,
                "width": 2,
                "height": 3,
                "previewable": True,
                "downloadable": False,
            }
        ]
        assert "private/claim" not in serialized
        assert "secret-hash" not in serialized
        assert "claim-secret" not in serialized
        assert "upload-secret" not in serialized
        await h.collect()

    asyncio.run(run())


def test_successful_run_emits_authoritative_message_committed() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        h.runtime.user_messages.append(
            {
                "id": "user-uuid-1",
                "role": "user",
                "content": "with attachment",
                "created_at": 0,
                "attachments": [],
            }
        )

        await h.enqueue(user_msg("with attachment", client_message_id="client-1"))
        await h.runtime.emit_success_result("done")

        events = await h.collect()
        committed = [event for event in events if event.event == "message_committed"]
        assert len(committed) == 1
        assert committed[0].payload == {
            "client_message_id": "client-1",
            "message": {
                "id": "user-uuid-1",
                "role": "user",
                "content": "with attachment",
                "created_at": 0,
                "run_id": None,
                "tool_events": [],
                "attachments": [],
                "info": [],
                "synthetic": False,
            },
        }
        assert events.index(committed[0]) < next(i for i, event in enumerate(events) if event.event == "message_end")

    asyncio.run(run())


def test_successful_run_without_visible_projection_still_completes_claim_and_run() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        completions = []

        async def record_completion(completion) -> None:
            completions.append(completion)

        actor = SessionActor("sess-1", port, completion_callback=record_completion)
        await actor.start()
        stream = actor.events()
        consumer = asyncio.create_task(_collect_stream(stream))
        await asyncio.sleep(0)
        await actor.enqueue(
            SendMessageCommand(
                client_message_id="cmid",
                text="go",
                tenant_id="tenant-1",
                claim_id="claim-1",
                attachments=[
                    RuntimeAttachment(
                        upload_id="upload-1",
                        relative_path="attachments/photo.png",
                        original_name="photo.png",
                        kind="image",
                        media_type="image/png",
                        size=1,
                        sha256="a" * 64,
                    )
                ],
            )
        )
        await asyncio.sleep(0)
        await port.session.emit_success_result("ok")
        for _ in range(10):
            await asyncio.sleep(0)
        await actor.close()
        events = await consumer

        assert not any(event.event == "message_committed" for event in events)
        assert terminal_codes(events) == ["completed"]
        assert len(completions) == 1
        assert completions[0].outcome == "committed"

    asyncio.run(run())


async def _collect_stream(stream) -> list[SseEvent]:
    return [event async for event in stream]


# --- graceful drain before container teardown (config-save rebuild) ----------


def test_drain_stops_active_run_and_emits_agent_stopped() -> None:
    """drain() interrupts the in-flight run and waits for its agent_stopped terminal.

    This is the graceful path taken before a config-save rebuild destroys the
    container: the front-end must receive a clean agent_stopped over its live
    events stream (neutral stop, partial answer kept) rather than a hard-cut.
    """

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first"))
        await h.runtime.emit_text("partial")
        await h.drain()
        assert h.actor.has_active_run is True

        # drain runs concurrently; the aborted result arrives on the stream and
        # lets it complete. It must return True (drained cleanly, not timed out).
        drain_task = asyncio.create_task(h.actor.drain(timeout=1.0))
        await h.drain()
        await h.runtime.emit_aborted_result()
        drained = await drain_task

        assert drained is True
        assert h.runtime.interrupt_calls == 1
        assert h.actor.has_active_run is False

        events = await h.collect()
        assert "partial" in text_of(events)
        assert terminal_codes(events) == ["agent_stopped"]

    asyncio.run(run())


def test_drain_is_noop_when_no_run_in_flight() -> None:
    """With no active run, drain() returns immediately without interrupting."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        assert h.actor.has_active_run is False
        drained = await h.actor.drain(timeout=1.0)

        assert drained is True
        assert h.runtime.interrupt_calls == 0

        await h.collect()

    asyncio.run(run())


def test_drain_times_out_without_deadlock_when_terminal_never_arrives() -> None:
    """If the aborted result never arrives, drain() returns False after timeout.

    The rebuild must never hang on a stuck run: drain is best-effort and bounded.
    """

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first"))
        await h.runtime.emit_text("partial")
        await h.drain()

        # No aborted result is ever emitted -> the idle event never sets.
        drained = await h.actor.drain(timeout=0.05)

        assert drained is False
        assert h.runtime.interrupt_calls == 1
        assert h.actor.has_active_run is True  # still in flight; teardown proceeds anyway

        await h.collect()

    asyncio.run(run())


def test_registry_drain_all_drains_every_actor_and_counts_clean_drains() -> None:
    """drain_all interrupts every live actor's active run and returns clean count.

    The Runner serves ONE app but many sessions; a config-save rebuild drains
    them all before the container dies. An idle actor drains as a no-op (still
    counted clean); a stuck one times out (not counted) but never blocks.
    """

    async def run() -> None:
        sessions: dict[str, FakeRuntimeSession] = {}

        def runtime_factory(session_id: str) -> FakeRuntimePort:
            port = FakeRuntimePort()
            sessions[session_id] = port.session
            return port

        registry = SessionRegistry(runtime_factory=runtime_factory)  # type: ignore[arg-type]
        # Two actors: one with an in-flight run (will drain cleanly), one idle.
        active = await registry.get_or_create("busy")
        await registry.get_or_create("idle")
        await active.enqueue(user_msg("go"))
        await asyncio.sleep(0)
        await sessions["busy"].emit_text("partial")
        for _ in range(20):
            await asyncio.sleep(0)
        assert active.has_active_run is True

        async def feed_terminal() -> None:
            # Let drain_all issue its Stop, then deliver the aborted result so the
            # busy actor reaches its terminal within the timeout.
            for _ in range(5):
                await asyncio.sleep(0)
            await sessions["busy"].emit_aborted_result()

        feeder = asyncio.create_task(feed_terminal())
        drained = await registry.drain_all(timeout=1.0)
        await feeder

        # Both actors reached idle: the busy one via agent_stopped, the idle one
        # as an immediate no-op.
        assert drained == 2
        assert sessions["busy"].interrupt_calls == 1
        assert sessions["idle"].interrupt_calls == 0
        await registry.close_all()

    asyncio.run(run())


def test_registry_reap_idle_closes_settled_idle_and_stuck_sessions_only() -> None:
    """reap_idle closes the two reclaimable classes and leaves everyone else.

    * A settled, no-subscriber session quiet >= idle bound -> closed.
    * An in-flight run whose SDK is silent >= stuck bound -> force-closed.
    * A settled session with a live subscriber -> kept.
    * A fresh session that just ran -> kept (below the idle bound).
    Only ``registry.close`` (not ``actor.close`` alone) drops it from ``_actors``,
    so the map shrinks by exactly the victim count.
    """

    async def run() -> None:
        sessions: dict[str, FakeRuntimeSession] = {}

        def runtime_factory(session_id: str) -> FakeRuntimePort:
            port = FakeRuntimePort()
            sessions[session_id] = port.session
            return port

        registry = SessionRegistry(
            runtime_factory=runtime_factory,
            idle_reclaim_seconds=300.0,
            stuck_reclaim_seconds=600.0,
        )  # type: ignore[arg-type]

        await registry.get_or_create("idle_quiet")
        await registry.get_or_create("stuck_inflight")
        await registry.get_or_create("subscribed")
        await registry.get_or_create("fresh")

        # Backdate ``_last_active`` so each actor looks idle/stuck by elapsed time
        # without actually waiting minutes. ``actor.idle_seconds`` reads this.
        idle_actor = registry.get("idle_quiet")
        stuck_actor = registry.get("stuck_inflight")
        sub_actor = registry.get("subscribed")
        assert idle_actor is not None
        assert stuck_actor is not None
        assert sub_actor is not None

        # Settle the idle actor (no run), then make it "quiet" for > idle bound.
        idle_actor._last_active = time.monotonic() - 400.0

        # Make the stuck actor carry an in-flight run whose SDK went silent for
        # > stuck bound.
        await stuck_actor.enqueue(user_msg("go"))
        await asyncio.sleep(0)
        assert stuck_actor.has_active_run is True
        stuck_actor._last_active = time.monotonic() - 700.0

        # The "subscribed" actor and the "fresh" actor both stay below the idle
        # bound, so neither should be reclaimed (the swept victim set is
        # idle_quiet + stuck_inflight only).
        sub_actor._last_active = time.monotonic()  # recently active -> kept
        fresh_actor = registry.get("fresh")
        assert fresh_actor is not None
        fresh_actor._last_active = time.monotonic()

        # Thresholds were injected via the registry constructor; only the
        # backdated victims qualify.
        reaped = await registry.reap_idle()

        assert reaped == 2  # idle_quiet + stuck_inflight only
        assert registry.get("idle_quiet") is None
        assert registry.get("stuck_inflight") is None
        assert registry.get("subscribed") is not None
        assert registry.get("fresh") is not None
        await registry.close_all()

    asyncio.run(run())


def test_single_output_reader_across_multiple_runs() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("one"))
        await h.runtime.emit_success_result("a")
        await h.drain()
        await h.enqueue(user_msg("two"))
        await h.runtime.emit_success_result("b")

        await h.collect()
        assert h.runtime.output_reader_count == 1
        assert h.port.open_calls == 1

    asyncio.run(run())


def test_start_run_registers_before_enqueue_and_streams_only_its_run() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        execution = await h.actor.start_run(user_msg("service", client_message_id="service-cmid"))
        await h.drain()
        await h.runtime.emit_text("service answer")
        await h.runtime.emit_success_result("service answer")

        events = [event async for event in execution.events]
        assert events[0].event == "message_accepted"
        assert all(event.run_id == execution.run_id for event in events)
        assert text_of(events) == "service answer"
        assert terminal_codes(events) == ["completed"]
        assert h.actor.run_subscriber_count == 0
        assert h.actor.has_active_service_run is False
        await h.actor.close()

    asyncio.run(run())


def test_blocking_run_applies_and_restores_internal_execution_policy() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        command = ExecuteRunCommand(
            client_message_id="c1",
            text="blocking",
            execution_policy=RunExecutionPolicy.blocking(),
        )

        execution = await h.actor.start_run(command)
        await h.drain()
        assert execution.response_mode == "blocking"
        assert h.runtime.permission_mode_calls == ["dontAsk"]
        assert {
            "AskUserQuestion",
            "EnterPlanMode",
            "ExitPlanMode",
            "Agent",
            "TaskCreate",
            "TaskUpdate",
            "TaskGet",
            "TaskList",
            "Monitor",
            "TaskOutput",
            "TaskStop",
        } <= h.runtime.disallowed_tool_calls[-1]

        await h.runtime.emit_success_result("done")
        await h.drain()
        assert h.runtime.permission_mode_calls == ["dontAsk", "bypassPermissions"]
        assert h.runtime.disallowed_tool_calls[-1] == frozenset()
        assert [event async for event in execution.events][-1].event == "message_end"
        await h.actor.close()

    asyncio.run(run())


def test_blocking_restore_updates_snapshot_and_dontask_notice_stays_private_before_streaming_run() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        options = type("Options", (), {"permission_mode": "plan", "model": None})()
        actor = SessionActor(session_id="sess-1", runtime=port, options=options)
        await actor.start()
        persistent_events: list[SseEvent] = []

        async def consume_persistent_view() -> None:
            async for event in actor.events():
                persistent_events.append(event)

        consumer = asyncio.create_task(consume_persistent_view())
        await asyncio.sleep(0)

        blocking = await actor.start_run(
            ExecuteRunCommand(
                client_message_id="c1",
                text="blocking",
                execution_policy=RunExecutionPolicy.blocking(),
            )
        )
        for _ in range(10):
            await asyncio.sleep(0)
        await port.session.emit_system("status", {"permissionMode": "dontAsk"})
        await port.session.emit_success_result("done")
        await blocking.events.aclose()
        for _ in range(10):
            await asyncio.sleep(0)
        system_notice = next(
            event
            for event in persistent_events
            if event.event == "system" and not str(event.payload.get("system_type", "")).startswith("knowledge_")
        )
        assert "permissionMode" not in system_notice.payload["data"]

        snapshot_stream = actor.events()
        snapshot = await snapshot_stream.__anext__()
        assert snapshot.payload["permission_mode"] == "plan"
        await snapshot_stream.aclose()

        streaming = await actor.start_run(
            ExecuteRunCommand(
                client_message_id="c2",
                text="streaming",
                execution_policy=RunExecutionPolicy(),
            )
        )
        await port.session.emit_success_result("done")
        assert [event async for event in streaming.events][-1].event == "message_end"
        assert port.session.permission_mode_calls == ["dontAsk", "plan"]
        await actor.close()
        await consumer

    asyncio.run(run())


def test_blocking_run_rejects_runtime_control_until_policy_restores() -> None:
    from core.agent_sdk.application.runner.session_actor import SessionBusyError

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        execution = await h.actor.start_run(
            ExecuteRunCommand(
                client_message_id="c1",
                text="blocking",
                execution_policy=RunExecutionPolicy.blocking(),
            )
        )
        await h.drain()

        with pytest.raises(SessionBusyError):
            await h.actor.execute_control(SetPermissionModeCommand(client_request_id="mode-1", mode="default"))

        await h.runtime.emit_success_result("done")
        await h.drain()
        assert [event async for event in execution.events][-1].event == "message_end"
        await h.actor.close()

    asyncio.run(run())


def test_blocking_run_queues_behind_ordinary_active_run() -> None:
    """start_run 排队语义(决策 6 修订):普通 run 在途时 blocking start_run
    排队等待而非 fail-fast;FIFO 推进。"""

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("ordinary"))
        await h.drain()

        blocking_task = asyncio.create_task(
            h.actor.start_run(
                ExecuteRunCommand(
                    client_message_id="c2", text="blocking", execution_policy=RunExecutionPolicy.blocking()
                )
            )
        )
        await h.drain()
        # 普通 run 未 terminal:blocking start_run 在排队,CLI 只收到了 ordinary
        assert not blocking_task.done()
        assert h.runtime.send_calls == ["ordinary"]

        await h.runtime.emit_success_result("ordinary done")
        for _ in range(50):
            await asyncio.sleep(0)
            if blocking_task.done():
                break
        assert blocking_task.done()
        execution = blocking_task.result()
        assert execution.response_mode == "blocking"
        await h.drain()
        assert h.runtime.send_calls == ["ordinary", "blocking"]

        await h.runtime.emit_success_result("blocking done")
        await h.drain()
        assert [event async for event in execution.events][-1].event == "message_end"
        await h.actor.close()

    asyncio.run(run())


def test_second_service_run_queues_until_first_terminal() -> None:
    """start_run 排队语义(决策 6 修订):同 actor 并发 start_run 按 FIFO 串行
    推进,不再 fail-fast —— back-to-back service trigger 不会看到 session_busy。"""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        first = await h.actor.start_run(user_msg("first", client_message_id="c1"))
        second_task = asyncio.create_task(h.actor.start_run(user_msg("second", client_message_id="c2")))
        await h.drain()
        # 第一个 run 未 terminal:第二个仍在排队,writer 只喂了 first
        assert not second_task.done()
        assert h.runtime.send_calls == ["first"]

        await h.runtime.emit_success_result("done")
        for _ in range(50):
            await asyncio.sleep(0)
            if second_task.done():
                break
        assert second_task.done()
        second = second_task.result()
        assert second.run_id != first.run_id
        await h.drain()
        # FIFO:first terminal 后 second 才被喂给 CLI
        assert h.runtime.send_calls == ["first", "second"]

        await h.runtime.emit_success_result("done again")
        await h.drain()
        assert [event async for event in first.events][-1].event == "message_end"
        assert [event async for event in second.events][-1].event == "message_end"
        await h.actor.close()

    asyncio.run(run())


def test_queued_start_run_wakes_and_raises_when_actor_closes() -> None:
    """排队中的 start_run 在 actor close 时被唤醒并以 RuntimeControlError 失败,
    不会挂在永不重置的 gate 上(registry 透明重建后由新 actor 承接)。"""
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        execution = await h.actor.start_run(user_msg("first", client_message_id="c1"))
        second_task = asyncio.create_task(h.actor.start_run(user_msg("second", client_message_id="c2")))
        await h.drain()
        assert not second_task.done()

        await h.actor.close()
        for _ in range(50):
            await asyncio.sleep(0)
            if second_task.done():
                break
        with pytest.raises(RuntimeControlError, match="closed"):
            second_task.result()
        # 在途 run 的订阅者收到 runtime_lost
        events = [event async for event in execution.events]
        assert events[-1].event == "error"
        assert events[-1].payload["code"] == "runtime_lost"

    asyncio.run(run())


def test_regular_enqueue_remains_midturn_while_service_run_is_active() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        execution = await h.actor.start_run(user_msg("service", client_message_id="c1"))
        await h.enqueue(user_msg("ordinary", client_message_id="c2"))
        await h.drain()

        assert h.runtime.send_calls == ["service", "ordinary"]
        assert h.actor.has_active_service_run is True
        await execution.events.aclose()
        await h.actor.close()

    asyncio.run(run())


def test_targeted_force_stop_rejects_wrong_run() -> None:
    from core.agent_sdk.application.runner.session_actor import RunNotActiveError

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        execution = await h.actor.start_run(user_msg("service"))
        await h.drain()

        with pytest.raises(RunNotActiveError):
            await h.actor.stop(run_id="different-run")
        assert h.runtime.interrupt_calls == 0

        await h.actor.stop(run_id=execution.run_id)
        await h.drain()
        assert h.runtime.interrupt_calls == 0
        assert h.actor.has_active_run is False
        await h.actor.close()

    asyncio.run(run())


def test_stale_queued_targeted_stop_does_not_interrupt_newer_run() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        first = await h.actor.start_run(user_msg("first"))
        await h.drain()
        await h.runtime.emit_success_result("first done")
        await h.drain()
        await h.actor.enqueue(StopCommand(client_message_id="stop", run_id=first.run_id))
        second = await h.actor.start_run(user_msg("second"))
        await h.drain()
        assert second.run_id != first.run_id
        assert h.runtime.interrupt_calls == 0
        await h.actor.close()

    asyncio.run(run())


def test_disconnecting_run_stream_does_not_release_lease_early() -> None:
    """订阅端断开 ≠ run 结束:租约保留到 terminal,后继 start_run 继续排队。"""

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        execution = await h.actor.start_run(user_msg("service"))
        await h.drain()
        first_event = await execution.events.__anext__()
        assert first_event.event == "message_accepted"
        await execution.events.aclose()

        assert h.actor.run_subscriber_count == 0
        assert h.actor.has_active_service_run is True

        second_task = asyncio.create_task(h.actor.start_run(user_msg("second")))
        await h.drain()
        assert not second_task.done()
        assert h.runtime.send_calls == ["service"]

        await h.runtime.emit_success_result("done")
        for _ in range(50):
            await asyncio.sleep(0)
            if second_task.done():
                break
        assert second_task.done()
        second = second_task.result()
        assert second.run_id != execution.run_id
        await h.drain()
        # 第一个租约在 terminal 后才放行第二个 run(FIFO)
        assert h.runtime.send_calls == ["service", "second"]
        await h.actor.close()

    asyncio.run(run())


def test_close_terminates_run_stream_and_releases_service_lease() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        execution = await h.actor.start_run(user_msg("service"))
        await h.drain()

        await h.actor.close()
        events = [event async for event in execution.events]
        assert events[-1].event == "error"
        assert events[-1].payload["code"] == "runtime_lost"
        assert h.actor.run_subscriber_count == 0
        assert h.actor.has_active_service_run is False

    asyncio.run(run())


def test_run_stream_overflow_emits_error_instead_of_silently_dropping_text() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, run_queue_size=2)
        await actor.start()
        execution = await actor.start_run(user_msg("service"))
        await asyncio.sleep(0)

        await port.session.emit_text("one")
        await port.session.emit_text("two")
        await port.session.emit_text("three")
        for _ in range(20):
            await asyncio.sleep(0)

        events = [event async for event in execution.events]
        assert events[-1].event == "error"
        assert events[-1].payload["code"] == "run_stream_overflow"
        await actor.close()

    asyncio.run(run())


def test_first_event_is_message_accepted() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("hello"))
        await h.runtime.emit_text("hi")
        await h.runtime.emit_success_result("hi")

        events = await h.collect()
        conversational_events = [
            event
            for event in events
            if event.event != "runtime_state"
            and not (event.event == "system" and str(event.payload.get("system_type", "")).startswith("knowledge_"))
        ]
        assert conversational_events[0].event == "message_accepted"

    asyncio.run(run())


def test_message_events_are_incremental_deltas() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("hi"))
        await h.runtime.emit_text("Hel")
        await h.runtime.emit_text("lo")
        await h.runtime.emit_success_result("Hello")

        events = await h.collect()
        deltas = [e.payload["answer"] for e in events if e.event == "message"]
        assert deltas == ["Hel", "lo"]

    asyncio.run(run())


def test_thinking_deltas_are_forwarded() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("think"))
        await h.runtime.emit_thinking("Let", message_id="msg-1")
        await h.runtime.emit_thinking(" me", message_id="msg-1")
        await h.runtime.emit_success_result("ok")

        events = await h.collect()
        thinking = [event.payload["thinking"] for event in events if event.event == "thinking"]
        assert thinking == ["Let", " me"]
        assert not any(event.event == "message_info" for event in events)
        assert any(event.event == "message_end" for event in events)

    asyncio.run(run())


def test_tool_event_becomes_agent_thought() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("do"))
        await h.runtime.emit_tool("tu-1", name="Read")
        await h.runtime.emit_success_result("ok")

        events = await h.collect()
        thoughts = [e for e in events if e.event == "agent_thought"]
        assert len(thoughts) == 1
        assert thoughts[0].payload["tool_use_id"] == "tu-1"

    asyncio.run(run())


def test_stop_emits_failure_result_for_in_flight_import() -> None:
    """A workspace import cancelled by Stop gets a synthesized failure tool_result
    so its card turns red instead of staying "running" forever (T7)."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("go"))
        await h.runtime.emit_tool("tu-import", name="clone")
        await h.runtime.emit_progress("tu-import", 0, None)
        await h.drain()  # let the reader track the in-flight import before Stop
        await h.enqueue(stop())
        await h.runtime.emit_aborted_result()

        events = await h.collect()
        results = [e for e in events if e.event == "agent_thought" and e.payload.get("kind") == "tool_result"]
        assert len(results) == 1
        assert results[0].payload["tool_use_id"] == "tu-import"
        assert results[0].payload["payload"]["is_error"] is True

    asyncio.run(run())


def test_stop_does_not_lose_import_progress_added_while_result_write_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("go"))
        await h.runtime.emit_tool("tu-old", name="clone")
        await h.runtime.emit_progress("tu-old", 0, None)
        await h.drain()

        original_emit = h.actor._emit
        result_write_started = asyncio.Event()
        release_result_write = asyncio.Event()

        async def gated_emit(event: SseEvent) -> None:
            if (
                event.event == "agent_thought"
                and event.payload.get("kind") == "tool_result"
                and event.payload.get("tool_use_id") == "tu-old"
                and event.payload.get("payload", {}).get("is_error") is True
            ):
                result_write_started.set()
                await release_result_write.wait()
            await original_emit(event)

        monkeypatch.setattr(h.actor, "_emit", gated_emit)
        await h.enqueue(stop())
        await asyncio.wait_for(result_write_started.wait(), timeout=1)
        # With the old ordering this was projected and inserted into the import
        # set, then clear() erased it without a terminal result after the gate.
        await h.runtime.emit_progress("tu-late", 1, 10)
        await h.drain()
        release_result_write.set()
        await h.runtime.emit_aborted_result()
        events = await h.collect()

        progress_ids = {
            event.payload.get("tool_use_id")
            for event in events
            if event.event == "agent_thought" and event.payload.get("kind") == "tool_progress"
        }
        result_ids = {
            event.payload.get("tool_use_id")
            for event in events
            if event.event == "agent_thought" and event.payload.get("kind") == "tool_result"
        }
        assert progress_ids <= result_ids
        assert h.actor._in_flight_imports == set()

    asyncio.run(run())


def test_completed_import_is_not_marked_failed_on_stop() -> None:
    """An import that already emitted tool_result before Stop is not re-failed."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("go"))
        await h.runtime.emit_tool("tu-import", name="clone")
        await h.runtime.emit_progress("tu-import", 11, 11)
        await h.runtime.emit_tool_result("tu-import", text="repo\nfiles=1\nbytes=11")
        await h.drain()
        await h.enqueue(stop())
        await h.runtime.emit_aborted_result()

        events = await h.collect()
        results = [e for e in events if e.event == "agent_thought" and e.payload.get("kind") == "tool_result"]
        assert len(results) == 1
        assert results[0].payload["payload"]["is_error"] is False

    asyncio.run(run())


def test_message_id_and_parent_tool_use_id_reach_the_wire() -> None:
    """Attribution fields carried by the neutral union must appear in the SSE
    payload so the front-end can merge by message_id and nest subagent activity
    by parent_tool_use_id."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("go"))
        # main-agent text: message_id set, parent None
        await h.runtime.emit_text("hi", message_id="msg-A", parent_tool_use_id=None)
        # subagent tool: both set
        await h.runtime.emit_tool("tu-c", name="Read", message_id="msg-S", parent_tool_use_id="tu-parent")
        await h.runtime.emit_success_result("ok")

        events = await h.collect()
        delta = next(e for e in events if e.event == "message")
        assert delta.payload["message_id"] == "msg-A"
        assert delta.payload["parent_tool_use_id"] is None
        thought = next(e for e in events if e.event == "agent_thought")
        assert thought.payload["message_id"] == "msg-S"
        assert thought.payload["parent_tool_use_id"] == "tu-parent"

    asyncio.run(run())


def test_two_concurrent_subscribers_each_receive_all_events_without_owning_completion() -> None:
    """Subscribers receive broadcasts while one SDK result owns completion."""

    async def run() -> None:
        port = FakeRuntimePort()
        completions = []

        async def record_completion(completion) -> None:
            completions.append(completion)

        actor = SessionActor(
            session_id="sess-1",
            runtime=port,
            options=None,
            completion_callback=record_completion,
        )
        await actor.start()

        a: list[SseEvent] = []
        b: list[SseEvent] = []

        async def consume(sink: list[SseEvent], stream) -> None:
            async for event in stream:
                sink.append(event)

        # Two independent subscribers, both live before any event is emitted.
        task_a = asyncio.create_task(consume(a, actor.events()))
        task_b = asyncio.create_task(consume(b, actor.events()))
        await asyncio.sleep(0)

        await actor.enqueue(
            SendMessageCommand(
                client_message_id="cmid",
                text="go",
                tenant_id="tenant-1",
                claim_id="claim-1",
                attachments=[
                    RuntimeAttachment(
                        upload_id="upload-1",
                        relative_path="attachments/photo.png",
                        original_name="photo.png",
                        kind="image",
                        media_type="image/png",
                        size=1,
                        sha256="a" * 64,
                    )
                ],
            )
        )
        await asyncio.sleep(0)
        await port.session.emit_text("Hel")
        await port.session.emit_text("lo")
        await port.session.emit_success_result("ok")
        for _ in range(20):
            await asyncio.sleep(0)

        await actor.close()
        await asyncio.wait_for(task_a, timeout=2)
        await asyncio.wait_for(task_b, timeout=2)

        # Neither subscriber is starved: both see the same full sequence and the
        # accepted user snapshot is safe for immediate rendering by an onlooker.
        assert text_of(a) == "Hello"
        assert text_of(b) == "Hello"
        assert [e.event for e in a] == [e.event for e in b]
        assert len(completions) == 1
        assert completions[0].outcome == "committed"
        accepted = next(event for event in a if event.event == "message_accepted")
        assert accepted.payload["client_message_id"] == "cmid"
        assert accepted.payload["message"]["content"] == "go"
        assert accepted.payload["message"]["attachments"][0]["name"] == "photo.png"

    asyncio.run(run())


def test_autonomous_result_does_not_finish_pending_human_run() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("human", client_message_id="c1"))
        await h.drain()
        accepted = next(event for event in h._events if event.event == "message_accepted")

        await h.runtime.emit_success_result("task done", origin_kind="task-notification")
        await h.drain()

        autonomous_end = next(event for event in h._events if event.event == "message_end")
        assert autonomous_end.run_id is None
        assert h.actor.has_active_run is True

        await h.runtime.emit_text("human answer")
        await h.runtime.emit_success_result("human answer", origin_kind="human")
        events = await h.collect()

        ends = [event for event in events if event.event == "message_end"]
        assert [event.run_id for event in ends] == [None, accepted.run_id]
        human_delta = next(event for event in events if event.event == "message")
        assert human_delta.run_id == accepted.run_id
        assert h.actor.has_active_run is False

    asyncio.run(run())


def test_autonomous_result_does_not_advance_two_pending_human_runs() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first", client_message_id="c1"))
        await h.enqueue(user_msg("second", client_message_id="c2"))
        await h.drain()
        accepted = [event for event in h._events if event.event == "message_accepted"]

        await h.runtime.emit_success_result("task done", origin_kind="task-notification")
        await h.runtime.emit_success_result("first done", origin_kind="human")
        await h.runtime.emit_text("second answer")
        await h.runtime.emit_success_result("second done", origin_kind="human")
        events = await h.collect()

        ends = [event for event in events if event.event == "message_end"]
        assert [event.run_id for event in ends] == [None, accepted[0].run_id, accepted[1].run_id]
        second_delta = next(event for event in events if event.event == "message")
        assert second_delta.run_id == accepted[1].run_id

    asyncio.run(run())


def test_midturn_message_injected_without_waiting_for_previous_run() -> None:
    """mid-turn: a second message enqueued while run 1 is still streaming must be
    injected immediately (writer not blocked on the previous run's terminal).
    Both messages get their own message_accepted with distinct run_ids; the SDK
    processes turns sequentially so run 1's events precede run 2's."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first", client_message_id="c1"))
        await h.runtime.emit_text("run1-a")
        # run 1 has NOT ended (no result yet); enqueue a second message mid-turn.
        await h.enqueue(user_msg("second", client_message_id="c2"))
        await h.drain()

        # Both messages reached the SDK without waiting for run 1's terminal.
        assert h.runtime.send_calls == ["first", "second"]

        events = h._events  # snapshot mid-flight (before close)
        accepted = [e for e in events if e.event == "message_accepted"]
        assert len(accepted) == 2
        run_ids = [e.run_id for e in accepted]
        assert run_ids[0] != run_ids[1]  # distinct runs
        assert [e.payload["client_message_id"] for e in accepted] == ["c1", "c2"]

        # Now let run 1 finish, then run 2 — sequentially.
        await h.runtime.emit_success_result("done1")
        await h.drain()
        await h.runtime.emit_text("run2-a")
        await h.runtime.emit_success_result("done2")
        events = await h.collect()

        ends = [e for e in events if e.event == "message_end"]
        assert len(ends) == 2
        # run 1's text is attributed to run 1, run 2's to run 2.
        run1_text = "".join(e.payload["answer"] for e in events if e.event == "message" and e.run_id == run_ids[0])
        run2_text = "".join(e.payload["answer"] for e in events if e.event == "message" and e.run_id == run_ids[1])
        assert run1_text == "run1-a"
        assert run2_text == "run2-a"

    asyncio.run(run())


def test_absorbed_mid_turn_orphan_run_is_reconciled() -> None:
    """Claude may absorb a mid-turn prompt into the active turn (no second Result).

    The platform still minted a second run_id on message_accepted; reconcile it
    from the transcript absorb marker so the Preview UI does not stay germinating.
    """

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first", client_message_id="c1"))
        await h.runtime.emit_text("run1")
        await h.enqueue(user_msg("second", client_message_id="c2"))
        await h.drain()

        accepted = [e for e in h._events if e.event == "message_accepted"]
        assert len(accepted) == 2
        run1, run2 = accepted[0].run_id, accepted[1].run_id

        # Simulate Claude writing absorbed_mid_turn while run1 is still active.
        h.actor._count_transcript_absorbs = lambda: 1  # type: ignore[method-assign]
        await h.runtime.emit_tool("t1", name="Bash")
        await h.drain()

        ends = [e for e in h._events if e.event == "message_end"]
        assert any(e.run_id == run2 for e in ends)
        assert list(h.actor._pending_run_ids) == [run1]

        await h.runtime.emit_success_result("done1")
        events = await h.collect()
        ends = [e for e in events if e.event == "message_end"]
        assert sorted(e.run_id for e in ends if e.run_id) == sorted([run1, run2])
        assert list(h.actor._pending_run_ids) == []

    asyncio.run(run())


def test_system_notice_passes_through_as_system_event() -> None:
    """A SdkSystemNotice (init / task_* / rate_limit / ...) is emitted as a
    ``system`` SSE event carrying system_type + data — full passthrough, not
    tied to a run."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("go"))
        await h.runtime.emit_system("task_started", {"task_id": "t-1", "description": "search"})
        await h.runtime.emit_success_result("ok")

        events = await h.collect()
        systems = [
            e
            for e in events
            if e.event == "system" and not str(e.payload.get("system_type", "")).startswith("knowledge_")
        ]
        assert len(systems) == 1
        assert systems[0].payload["system_type"] == "task_started"
        assert systems[0].payload["data"]["task_id"] == "t-1"

    asyncio.run(run())


def test_events_seed_failed_and_skipped_knowledge_after_runtime_state() -> None:
    async def run() -> None:
        failed_port = FakeRuntimePort()
        failed_port.knowledge = KnowledgeInjectOutcome.failed("budget_timeout")
        failed = SessionActor(session_id="sess-1", runtime=failed_port, options=None)
        await failed.start()
        failed_events = []
        async for event in failed.events():
            failed_events.append(event)
            if len(failed_events) == 2:
                break
        assert failed_events[0].event == "runtime_state"
        assert failed_events[1].payload["system_type"] == "knowledge_failed"
        assert failed_events[1].payload["data"] == {"status": "failed", "reason": "budget_timeout"}
        await failed.close()

        skipped_port = FakeRuntimePort()
        skipped_port.knowledge = KnowledgeInjectOutcome(status=KnowledgeInjectStatus.SKIPPED)
        skipped = SessionActor(session_id="sess-1", runtime=skipped_port, options=None)
        await skipped.start()
        skipped_events = []
        async for event in skipped.events():
            skipped_events.append(event)
            if len(skipped_events) == 2:
                break
        assert skipped_events[1].payload["system_type"] == "knowledge_none"
        await skipped.close()

        empty_port = FakeRuntimePort()
        empty_port.knowledge = KnowledgeInjectOutcome.empty()
        empty = SessionActor(session_id="sess-1", runtime=empty_port, options=None)
        await empty.start()
        empty_events = []
        async for event in empty.events():
            empty_events.append(event)
            if len(empty_events) == 2:
                break
        assert empty_events[1].payload["system_type"] == "knowledge_failed"
        assert empty_events[1].payload["data"]["reason"] == "empty"
        await empty.close()

    asyncio.run(run())


def test_status_notice_updates_permission_mode_and_emits_runtime_state() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.runtime.emit_system("status", {"permissionMode": "plan"})
        await h.drain()

        state = _events_by(h._events, "runtime_state")
        assert state[-1].payload["permission_mode"] == "plan"
        systems = _events_by(h._events, "system")
        assert systems[-1].payload["data"]["permissionMode"] == "plan"
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_init_notice_updates_permission_mode_and_ignores_unknown_mode() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.runtime.emit_system("init", {"current_permission_mode": "acceptEdits"})
        await h.runtime.emit_system("status", {"permissionMode": "unknown"})
        await h.drain()

        state = _events_by(h._events, "runtime_state")
        assert len(state) == 2  # Initial snapshot plus the valid init transition only.
        assert state[-1].payload["permission_mode"] == "acceptEdits"
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_events_ping_does_not_terminate_the_stream() -> None:
    """Regression: an idle events stream yields _PING on timeout and KEEPS GOING.

    Earlier the transport wrapped __anext__ in asyncio.wait_for; a ping timeout
    cancelled the generator's queue.get(), terminating the stream after the first
    ping — so the events channel dropped every ping_interval. The ping is now
    generated inside the generator, so idling never ends it."""

    async def run() -> None:
        port = FakeRuntimePort()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None)
        await actor.start()

        gen = actor.events(ping_interval=0.02)
        # Every subscription begins with a current runtime snapshot, then the
        # eager-knowledge terminal state. Idle pings follow those two frames.
        initial = await gen.__anext__()
        assert isinstance(initial, SseEvent)
        assert initial.event == "runtime_state"
        knowledge = await gen.__anext__()
        assert knowledge.payload["system_type"] == "knowledge_none"
        # Idle: the next item must be a ping (not a stream end).
        first = await gen.__anext__()
        assert first is _PING
        # Another idle interval → another ping (generator survived the first).
        second = await gen.__anext__()
        assert second is _PING
        # A real event still comes through afterwards (stream is alive).
        await actor.enqueue(user_msg("go"))
        await port.session.emit_text("hi", message_id="m1")
        await port.session.emit_success_result("hi")
        seen_message = False
        for _ in range(50):
            item = await asyncio.wait_for(gen.__anext__(), timeout=1)
            if item is _PING:
                continue
            if item.event == "message":
                seen_message = True
                break
        assert seen_message
        await actor.close()

    asyncio.run(run())


def test_result_without_pending_run_emits_message_end_with_null_run_id() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.runtime.emit_success_result("orphan")

        events = await h.collect()
        terminal = next(event for event in events if event.event == "message_end")
        assert terminal.run_id is None
        assert terminal.to_wire()["run_id"] is None

    asyncio.run(run())


def test_success_result_emits_message_end_and_session_continues() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first"))
        await h.runtime.emit_success_result("done1")
        await h.drain()
        await h.enqueue(user_msg("second"))
        await h.runtime.emit_success_result("done2")

        events = await h.collect()
        ends = [e for e in events if e.event == "message_end"]
        assert len(ends) == 2  # session stayed open for the second run
        assert h.runtime.send_calls == ["first", "second"]

    asyncio.run(run())


def test_failed_result_emits_error_and_session_continues() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first"))
        await h.runtime.emit_failed_result()
        await h.drain()
        await h.enqueue(user_msg("second"))
        await h.runtime.emit_success_result("done")

        events = await h.collect()
        failed = next(event for event in events if event.event == "error")
        assert failed.payload == {"code": "sdk_result_error", "status": 503, "message": "Claude runtime request failed"}
        assert h.runtime.send_calls == ["first", "second"]

    asyncio.run(run())


def test_aborted_result_consumes_user_message_claim_so_next_run_keeps_its_own_content() -> None:
    """Regression: an aborted run's Result must still consume its user-message
    claim. Skipping the claim on an aborted turn leaves the stale claim for the
    NEXT run's Result, whose message_committed then carries the aborted run's
    user text — the frontend replaces the new bubble's content with the old
    message (observed live: Stop during a queued turn, then the queued run's
    reply swapped its own bubble back to the previous message)."""

    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("first", client_message_id="c1"))
        await h.runtime.emit_text("run1-a")
        await h.drain()
        accepted = [e for e in h._events if e.event == "message_accepted"]
        run1 = accepted[0].run_id
        assert run1 is not None
        h.actor._aborting_run_ids.add(run1)  # Stop marks the run aborting
        h.runtime.user_messages.append({"id": "user-uuid-1", "role": "user", "content": "first", "created_at": 0})

        await h.runtime.emit_aborted_result()
        await h.drain()
        # Aborted turn: claim consumed silently — no message_committed.
        assert not [e for e in h._events if e.event == "message_committed"]
        assert h.runtime.user_messages == deque()

        await h.enqueue(user_msg("second", client_message_id="c2"))
        await h.drain()
        h.runtime.user_messages.append({"id": "user-uuid-2", "role": "user", "content": "second", "created_at": 0})
        await h.runtime.emit_success_result("done2")
        await h.drain()

        events = await h.collect()
        commits = [e for e in events if e.event == "message_committed"]
        assert len(commits) == 1
        assert commits[0].run_id != run1
        assert commits[0].payload["message"]["content"] == "second"

    asyncio.run(run())


def test_each_run_has_exactly_one_terminal() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("m"))
        await h.runtime.emit_text("partial")
        await h.runtime.emit_success_result("partial")

        events = await h.collect()
        terminals = [e for e in events if e.event in ("message_end", "error")]
        assert len(terminals) == 1
        assert terminals[0].event == "message_end"

    asyncio.run(run())


def test_sequence_is_monotonic() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("m"))
        await h.runtime.emit_text("a")
        await h.runtime.emit_text("b")
        await h.runtime.emit_success_result("ab")

        events = await h.collect()
        seqs = [e.sequence for e in events]
        assert seqs == sorted(seqs)
        assert len(set(seqs)) == len(seqs)

    asyncio.run(run())


def test_public_stop_immediately_settles_when_interrupt_hangs() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("stalled tool"))
        await h.drain()
        h.runtime.interrupt_block = True

        await asyncio.wait_for(h.actor.stop(), timeout=0.1)
        events = await h.collect()

        assert h.runtime.interrupt_calls == 0
        assert h.runtime.abort_calls == 1
        assert terminal_codes(events) == ["agent_stopped"]
        assert h.actor.has_active_run is False
        assert h.actor.is_closed is True
        assert h.actor.is_disconnected is True

    asyncio.run(run())


def test_public_stop_immediately_settles_when_writer_already_crashed() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("stalled tool"))
        await h.drain()
        assert h.actor._writer_task is not None
        h.actor._writer_task.cancel()
        await asyncio.gather(h.actor._writer_task, return_exceptions=True)

        await asyncio.wait_for(h.actor.stop(), timeout=0.1)
        events = await h.collect()

        assert terminal_codes(events) == ["agent_stopped"]
        assert h.actor.has_active_run is False
        assert h.actor.is_disconnected is True

    asyncio.run(run())


def test_public_stop_rejects_accepted_message_before_writer_starts_it() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.actor.enqueue(user_msg("queued", client_message_id="queued-cmid"))
        assert h.actor.has_active_run is False

        await asyncio.wait_for(h.actor.stop(), timeout=0.1)
        events = await h.collect()

        assert h.runtime.send_calls == []
        rejected = [event for event in events if event.payload.get("code") == "message_rejected"]
        assert len(rejected) == 1
        assert rejected[0].payload["client_message_id"] == "queued-cmid"

    asyncio.run(run())


def test_public_stop_covers_service_run_before_fifo_registration() -> None:
    async def run() -> None:
        completions = []

        async def record_completion(completion) -> None:
            completions.append(completion)

        h = ActorHarness(completion_callback=record_completion)
        await h.start()
        h.runtime.disallowed_tools_block.set()
        command = ExecuteRunCommand(
            **attachment_msg("must not start", "service-startup").model_dump(),
            execution_policy=RunExecutionPolicy.blocking(),
        )
        execution = await h.actor.start_run(command)
        for _ in range(20):
            await asyncio.sleep(0)
            if h.runtime.disallowed_tool_calls:
                break
        assert h.actor.has_active_service_run is True
        assert h.actor.has_active_run is False

        await asyncio.wait_for(h.actor.stop(run_id=execution.run_id), timeout=0.1)
        events = [event async for event in execution.events]

        assert terminal_codes(events) == ["agent_stopped"]
        assert h.runtime.send_calls == []
        assert h.runtime.abort_calls == 1
        await asyncio.gather(*list(h.actor._completion_tasks))
        assert [item.outcome for item in completions] == ["failed"]
        assert [item.client_message_id for item in completions] == ["service-startup"]
        assert [item.upload_ids for item in completions] == [("upload-service-startup",)]

    asyncio.run(run())


def test_public_stop_with_full_service_queue_emits_one_stopped_terminal() -> None:
    async def run() -> None:
        h = ActorHarness()
        h.actor._run_queue_size = 1
        await h.start()
        execution = await h.actor.start_run(
            ExecuteRunCommand(
                client_message_id="slow-consumer",
                text="run",
                execution_policy=RunExecutionPolicy.blocking(),
            )
        )
        await h.drain()
        subscription = h.actor._run_subscriptions[execution.run_id]
        assert subscription.queue.full()

        await asyncio.wait_for(h.actor.stop(run_id=execution.run_id), timeout=0.1)
        await h.drain()
        stopped = [event for event in h._events if event.payload.get("code") == "agent_stopped"]
        assert len(stopped) == 1
        assert h.actor.has_active_service_run is False
        async for _event in execution.events:
            pass
        await h.collect()

    asyncio.run(run())


def test_public_stop_on_idle_session_is_noop() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.actor.stop()
        await h.enqueue(user_msg("still alive"))
        await h.drain()

        assert h.runtime.send_calls == ["still alive"]
        assert h.actor.is_closed is False
        assert h.runtime.interrupt_calls == 0
        await h.collect()

    asyncio.run(run())


def test_public_stop_emits_terminal_before_disconnect_finishes() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("stalled tool"))
        await h.drain()
        h.runtime.disconnect_block = True
        h.runtime.interrupt_block = True
        try:
            await asyncio.wait_for(h.actor.stop(), timeout=0.1)
            await asyncio.wait_for(h.runtime.disconnect_started.wait(), timeout=0.1)
            await h.drain()
            assert terminal_codes(list(h._events)) == ["agent_stopped"]
            assert h.actor.has_active_run is False
            assert h.actor.is_disconnected is True
            assert h.actor._cleanup_task is not None
            assert h.actor._cleanup_task.done() is False
        finally:
            h.runtime.disconnect_release.set()
            if h.actor._cleanup_task is not None:
                await h.actor._cleanup_task
            await h.collect()

    asyncio.run(run())


def test_public_stop_escapes_stuck_graceful_close() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        h.runtime.disconnect_block = True
        close_task = asyncio.create_task(h.actor.close())
        await asyncio.wait_for(h.runtime.disconnect_started.wait(), timeout=0.1)
        assert h.actor.is_closed is True
        assert h.actor.is_disconnected is False

        await asyncio.wait_for(h.actor.stop(), timeout=0.1)
        assert h.runtime.abort_calls == 1
        assert h.actor.is_disconnected is True
        cleanup_task = h.actor._cleanup_task
        assert cleanup_task is not None
        h.runtime.disconnect_release.set()
        await asyncio.gather(close_task, cleanup_task)
        await h.collect()

    asyncio.run(run())


def test_forced_stop_does_not_wait_for_app_event_http() -> None:
    async def run() -> None:
        report_started = asyncio.Event()
        report_release = asyncio.Event()

        async def blocked_report(_session_id, _tenant_id, *, is_end) -> None:
            report_started.set()
            await report_release.wait()

        h = ActorHarness(app_event_emitter=blocked_report)
        await h.start()
        await h.enqueue(user_msg("stalled tool").model_copy(update={"tenant_id": "tenant-1"}))
        await h.drain()
        await asyncio.wait_for(report_started.wait(), timeout=0.1)

        await asyncio.wait_for(h.actor.stop(), timeout=0.1)
        await h.drain()
        assert terminal_codes(list(h._events)) == ["agent_stopped"]
        assert report_release.is_set() is False
        report_release.set()
        await asyncio.gather(*list(h.actor._app_event_tasks))
        await h.collect()

    asyncio.run(run())


def test_stop_calls_interrupt_once() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("m"))
        await h.runtime.emit_text("x")
        await h.drain()
        await h.enqueue(stop())
        await h.runtime.emit_aborted_result()

        await h.collect()
        assert h.runtime.interrupt_calls == 1

    asyncio.run(run())


def test_writer_exception_emits_one_terminal_and_force_recycles() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        h.runtime.send_error = RuntimeError("send failed")

        original_note_removed = h.actor._note_run_removed

        def fail_during_send_cleanup(run_id: str) -> None:
            h.actor._note_run_removed = original_note_removed  # type: ignore[method-assign]
            raise RuntimeError("writer exploded during send cleanup")

        h.actor._note_run_removed = fail_during_send_cleanup  # type: ignore[method-assign]
        execution = await h.actor.start_run(user_msg("service"))
        for _ in range(100):
            await asyncio.sleep(0)
            if h.actor.is_disconnected:
                break

        await h.actor.stop()
        events = [event async for event in execution.events]

        assert terminal_codes(events) == ["runtime_error"]
        assert h.actor.has_active_run is False
        assert h.actor.is_disconnected is True
        assert h.runtime.abort_calls == 1

    asyncio.run(run())


def test_interrupt_failure_settles_every_pending_run_and_recycles() -> None:
    async def run() -> None:
        completions = []
        closed = []

        async def record_completion(completion) -> None:
            completions.append(completion)

        async def close_callback(session_id: str, actor: SessionActor) -> None:
            closed.append((session_id, actor))

        h = ActorHarness(completion_callback=record_completion, close_callback=close_callback)
        await h.start()
        await h.enqueue(attachment_msg("first", client_message_id="c1"))
        await h.enqueue(attachment_msg("second", client_message_id="c2"))
        await h.drain()
        assert h.runtime.send_calls == ["first", "second"]

        h.runtime.interrupt_error = RuntimeError("interrupt writer unavailable")
        await h.enqueue(stop())
        await h.drain()
        events = await h.collect()

        assert terminal_codes(events) == ["agent_stopped", "agent_stopped"]
        accepted_ids = [event.run_id for event in events if event.event == "message_accepted"]
        stopped_ids = [
            event.run_id for event in events if event.event == "error" and event.payload.get("code") == "agent_stopped"
        ]
        assert stopped_ids == accepted_ids
        assert [completion.outcome for completion in completions] == ["failed", "failed"]
        assert not any(event.event == "message_committed" for event in events)
        assert not any(event.payload.get("code") == "runtime_lost" for event in events)
        assert h.actor.has_active_run is False
        assert h.actor.is_closed is True
        assert h.actor.is_disconnected is True
        assert closed == [("sess-1", h.actor)]

    asyncio.run(run())


def test_interrupt_failure_releases_service_stream_and_rejects_queued_start() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        first = await h.actor.start_run(user_msg("service"))
        await h.drain()
        second_task = asyncio.create_task(h.actor.start_run(user_msg("queued")))
        await h.drain()
        assert not second_task.done()

        h.runtime.interrupt_error = RuntimeError("interrupt failed")
        await h.actor.enqueue(StopCommand(client_message_id="stop", run_id=first.run_id))
        await h.drain()

        events = [event async for event in first.events]
        assert terminal_codes(events) == ["agent_stopped"]
        assert not any(event.payload.get("code") == "runtime_lost" for event in events)
        with pytest.raises(RuntimeControlError, match="closed"):
            await second_task
        with pytest.raises(RuntimeControlError, match="clos"):
            await h.actor.enqueue(user_msg("new work"))
        assert h.runtime.send_calls == ["service"]
        assert h.actor.has_active_service_run is False
        await h.collect()

    asyncio.run(run())


def test_interrupt_timeout_settles_without_waiting_for_stuck_reaper(monkeypatch) -> None:
    monkeypatch.setattr("core.agent_sdk.application.runner.session_actor._INTERRUPT_TIMEOUT_SECONDS", 0.001)

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("first"))
        h.runtime.interrupt_block = True
        started = time.monotonic()
        await h.enqueue(stop())
        await asyncio.sleep(0.03)
        await h.drain()
        events = await h.collect()

        assert time.monotonic() - started < 1.0
        assert terminal_codes(events) == ["agent_stopped"]
        assert h.actor.is_closed is True
        assert h.actor.is_disconnected is True

    asyncio.run(run())


def test_late_result_and_interrupt_failure_do_not_double_settle() -> None:
    async def run() -> None:
        completion_started = asyncio.Event()
        release_completion = asyncio.Event()
        completions = []

        async def record_completion(completion) -> None:
            completions.append(completion)
            completion_started.set()
            await release_completion.wait()

        h = ActorHarness(completion_callback=record_completion)
        await h.start()
        await h.enqueue(attachment_msg("first", client_message_id="late-result"))
        await h.drain()
        await h.runtime.emit_success_result("done")
        await asyncio.wait_for(completion_started.wait(), timeout=1.0)

        # Completion reporting is outside the projection lock. The late Result
        # already popped its FIFO claim, so interrupt settlement must not emit a
        # second terminal for that run.
        h.runtime.interrupt_error = RuntimeError("interrupt failed")
        await h.enqueue(stop())
        await h.drain()
        release_completion.set()
        await h.drain()
        events = await h.collect()

        assert terminal_codes(events) == ["completed"]
        assert [completion.outcome for completion in completions] == ["committed"]
        assert not any(event.payload.get("code") == "agent_stopped" for event in events)
        assert h.actor.has_active_run is False
        assert h.actor.is_closed is True

    asyncio.run(run())


def test_ephemeral_recycle_does_not_cancel_normal_completion() -> None:
    async def run() -> None:
        completion_started = asyncio.Event()
        release_completion = asyncio.Event()
        completion_finished = asyncio.Event()
        completion_cancelled = asyncio.Event()

        async def record_completion(_completion) -> None:
            completion_started.set()
            try:
                await release_completion.wait()
            except asyncio.CancelledError:
                completion_cancelled.set()
                raise
            completion_finished.set()

        h = ActorHarness(completion_callback=record_completion)
        h.actor._ephemeral = True
        await h.start()
        await h.enqueue(attachment_msg("first", client_message_id="ephemeral-completion"))
        await h.drain()
        await h.runtime.emit_success_result("done")
        await asyncio.wait_for(completion_started.wait(), timeout=1.0)
        try:
            for _ in range(100):
                await asyncio.sleep(0.005)
                if h.actor.is_closed:
                    break
            assert h.actor.is_closed is True
            assert completion_finished.is_set() is False
            assert completion_cancelled.is_set() is False
        finally:
            release_completion.set()
            events = await h.collect()
        await asyncio.wait_for(completion_finished.wait(), timeout=1.0)
        assert completion_cancelled.is_set() is False
        assert terminal_codes(events) == ["completed"]

    asyncio.run(run())


def test_interrupt_failure_emits_terminal_before_abort_retry() -> None:
    async def run() -> None:
        closed = []

        async def close_callback(session_id: str, actor: SessionActor) -> None:
            closed.append((session_id, actor))

        h = ActorHarness(close_callback=close_callback)
        await h.start()
        await h.enqueue(user_msg("first"))
        h.runtime.interrupt_error = RuntimeError("interrupt failed")
        h.runtime.abort_error = RuntimeError("abort failed")
        await h.enqueue(stop())
        await h.drain()

        assert h.actor.is_closed is True
        assert h.actor.is_disconnected is False
        assert h.runtime.abort_calls == 1
        assert h.runtime.disconnect_calls == 0
        assert closed == []
        assert terminal_codes(list(h._events)) == ["agent_stopped"]

        h.runtime.abort_error = None
        # Once forced, registry/reaper retries must never fall back to graceful.
        await h.actor.close()
        assert h.actor.is_disconnected is True
        assert h.runtime.abort_calls == 2
        await h.collect()

    asyncio.run(run())


def test_writer_failure_rejects_queued_attachment_and_reports_completion() -> None:
    async def run() -> None:
        completions = []

        async def record_completion(completion) -> None:
            completions.append(completion)

        h = ActorHarness(completion_callback=record_completion)
        await h.start()
        projection_started = asyncio.Event()
        fail_projection = asyncio.Event()
        original_emit = h.actor._emit

        async def blocked_then_failed_projection(event) -> None:
            if event.event == "message_accepted" and not projection_started.is_set():
                projection_started.set()
                await fail_projection.wait()
                raise RuntimeError("unexpected writer failure")
            await original_emit(event)

        h.actor._emit = blocked_then_failed_projection
        await h.actor.enqueue(attachment_msg("first", "writer-first"))
        await asyncio.wait_for(projection_started.wait(), timeout=0.1)
        await h.actor.enqueue(attachment_msg("queued", "writer-queued"))
        fail_projection.set()
        await h.drain()
        events = await h.collect()

        assert h.actor.is_disconnected is True
        assert h.runtime.send_calls == []
        rejected = [
            event.payload.get("client_message_id")
            for event in events
            if event.payload.get("code") == "message_rejected"
        ]
        assert "writer-queued" in rejected
        assert [item.outcome for item in completions] == ["failed", "failed"]
        assert h.actor._commands.empty()

    asyncio.run(run())


def test_reader_failure_recycles_and_rejects_new_work() -> None:
    async def run() -> None:
        h = ActorHarness()
        fail_reader = asyncio.Event()

        async def failed_messages():
            await fail_reader.wait()
            raise RuntimeError("reader disconnected")
            yield  # pragma: no cover

        h.runtime.messages = failed_messages
        await h.start()
        await h.enqueue(attachment_msg("reader-run", "reader-first"))
        await h.drain()
        fail_reader.set()
        await h.drain()
        events = await h.collect()

        assert h.actor.is_disconnected is True
        assert terminal_codes(events) == ["runtime_error"]
        with pytest.raises(RuntimeControlError, match="clos"):
            await h.actor.enqueue(user_msg("must be rejected"))

    asyncio.run(run())


def test_reader_clean_eof_recycles_and_settles_pending_work() -> None:
    async def run() -> None:
        h = ActorHarness()
        end_reader = asyncio.Event()

        async def clean_eof_messages():
            await end_reader.wait()
            return
            yield  # pragma: no cover

        h.runtime.messages = clean_eof_messages
        await h.start()
        await h.enqueue(attachment_msg("reader-run", "reader-eof"))
        await h.drain()
        end_reader.set()
        await h.drain()
        events = await h.collect()

        assert h.actor.is_disconnected is True
        assert h.actor._writer_task.done()
        assert h.runtime.abort_calls == 1
        assert terminal_codes(events) == ["runtime_error"]
        with pytest.raises(RuntimeControlError, match="clos"):
            await h.actor.enqueue(user_msg("must be rejected"))

    asyncio.run(run())


def test_full_run_queue_cannot_prevent_interrupt_failure_recycle() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, run_queue_size=1)
        await actor.start()
        execution = await actor.start_run(user_msg("service"))
        for _ in range(20):
            await asyncio.sleep(0)
        # The unread message_accepted occupies the only queue slot.
        assert execution.events is not None
        port.session.interrupt_error = RuntimeError("interrupt failed")
        try:
            await actor.enqueue(stop())
            for _ in range(100):
                await asyncio.sleep(0)
                if actor.is_closed:
                    break
            assert actor.is_closed is True
            events = await asyncio.wait_for(_collect_stream(execution.events), timeout=1.0)
            assert events[-1].payload["code"] == "run_stream_overflow"
        finally:
            # Let the original broken implementation clean up after its assertion.
            actor._run_subscriptions.clear()
            await actor.close()

    asyncio.run(run())


def test_interrupt_failure_rejects_accepted_queued_message() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("first", client_message_id="first-cmid"))
        await h.drain()
        interrupt_started = asyncio.Event()
        release_interrupt = asyncio.Event()

        async def blocked_interrupt() -> None:
            interrupt_started.set()
            await release_interrupt.wait()
            raise RuntimeError("interrupt failed")

        h.runtime.interrupt = blocked_interrupt  # type: ignore[method-assign]
        await h.enqueue(stop())
        await asyncio.wait_for(interrupt_started.wait(), timeout=1.0)
        # This POST has already returned accepted, but the writer cannot create
        # its run until the in-flight interrupt settles.
        await h.actor.enqueue(user_msg("second", client_message_id="second-cmid"))
        release_interrupt.set()
        events = await h.collect()

        assert h.runtime.send_calls == ["first"]
        rejected = [event for event in events if event.payload.get("code") == "message_rejected"]
        assert len(rejected) == 1
        assert rejected[0].payload["client_message_id"] == "second-cmid"

    asyncio.run(run())


def test_interrupt_failure_recycles_without_waiting_for_completion(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.application.runner.session_actor._COMPLETION_TIMEOUT_SECONDS",
        0.01,
        raising=False,
    )

    async def run() -> None:
        completion_started = asyncio.Event()

        async def stuck_completion(_completion) -> None:
            completion_started.set()
            await asyncio.Future()

        h = ActorHarness(completion_callback=stuck_completion)
        await h.start()
        await h.enqueue(attachment_msg("first", client_message_id="attachment-cmid"))
        await h.drain()
        h.runtime.interrupt_error = RuntimeError("interrupt failed")
        try:
            await h.enqueue(stop())
            await asyncio.wait_for(completion_started.wait(), timeout=1.0)
            for _ in range(100):
                await asyncio.sleep(0)
                if h.actor.is_closed:
                    break
            assert h.actor.is_closed is True
        finally:
            events = await h.collect()
        assert terminal_codes(events) == ["agent_stopped"]
        await asyncio.sleep(0.02)

    asyncio.run(run())


@pytest.mark.parametrize("interrupt_fails", [True, False])
def test_normal_completion_cannot_block_stop_settlement(monkeypatch, interrupt_fails: bool) -> None:
    monkeypatch.setattr("core.agent_sdk.application.runner.session_actor._INTERRUPT_TIMEOUT_SECONDS", 0.01)

    async def run() -> None:
        completion_started = asyncio.Event()

        async def stuck_completion(_completion) -> None:
            completion_started.set()
            await asyncio.Future()

        h = ActorHarness(completion_callback=stuck_completion)
        await h.start()
        await h.enqueue(attachment_msg("first", client_message_id="first-cmid"))
        await h.drain()
        await h.runtime.emit_success_result("done")
        await asyncio.wait_for(completion_started.wait(), timeout=1.0)
        # A second SDK turn is now active while the first turn's completion
        # callback is permanently blocked in the reader task.
        await h.enqueue(user_msg("second"))
        await h.drain()
        if interrupt_fails:
            h.runtime.interrupt_error = RuntimeError("interrupt failed")
        try:
            await h.enqueue(stop())
            for _ in range(200):
                await asyncio.sleep(0.005)
                if h.actor.is_closed:
                    break
            assert h.actor.is_closed is True
            assert h.actor.has_active_run is False
        finally:
            events = await h.collect()
        assert terminal_codes(events) == ["completed", "agent_stopped"]
        assert h.runtime.send_calls == ["first", "second"]
        with pytest.raises(RuntimeControlError, match="runtime session is clos"):
            await h.actor.enqueue(user_msg("third"))
        assert h.runtime.send_calls == ["first", "second"]

    asyncio.run(run())


@pytest.mark.parametrize("interrupt_fails", [True, False])
def test_absorbed_completion_cannot_block_stop_settlement(monkeypatch, interrupt_fails: bool) -> None:
    monkeypatch.setattr("core.agent_sdk.application.runner.session_actor._INTERRUPT_TIMEOUT_SECONDS", 0.01)

    async def run() -> None:
        completion_started = asyncio.Event()

        async def stuck_completion(_completion) -> None:
            completion_started.set()
            await asyncio.Future()

        h = ActorHarness(completion_callback=stuck_completion)
        await h.start()
        await h.enqueue(user_msg("first"))
        await h.runtime.emit_text("run1")
        await h.enqueue(attachment_msg("second", client_message_id="absorbed-cmid"))
        await h.drain()
        h.actor._count_transcript_absorbs = lambda: 1  # type: ignore[method-assign]
        await h.runtime.emit_tool("tool-1", name="Bash")
        await asyncio.wait_for(completion_started.wait(), timeout=1.0)
        if interrupt_fails:
            h.runtime.interrupt_error = RuntimeError("interrupt failed")
        try:
            await h.enqueue(stop())
            for _ in range(200):
                await asyncio.sleep(0.005)
                if h.actor.is_closed:
                    break
            assert h.actor.is_closed is True
            assert h.actor.has_active_run is False
        finally:
            events = await h.collect()
        assert terminal_codes(events) == ["completed", "agent_stopped"]
        with pytest.raises(RuntimeControlError, match="runtime session is clos"):
            await h.actor.enqueue(user_msg("third"))

    asyncio.run(run())


def test_send_failure_completion_cannot_block_writer_or_stop() -> None:
    async def run() -> None:
        completion_started = asyncio.Event()

        async def stuck_completion(_completion) -> None:
            completion_started.set()
            await asyncio.Future()

        async def failing_send(_command) -> None:
            raise RuntimeError("send failed")

        h = ActorHarness(completion_callback=stuck_completion)
        h.runtime.send = failing_send  # type: ignore[method-assign]
        await h.start()
        try:
            await h.enqueue(attachment_msg("first", client_message_id="send-failure-cmid"))
            await asyncio.wait_for(completion_started.wait(), timeout=1.0)
            for _ in range(100):
                await asyncio.sleep(0.005)
                if "runtime_error" in terminal_codes(h._events):
                    break
            assert terminal_codes(h._events) == ["runtime_error"]
            assert h.actor._writer_task is not None
            assert not h.actor._writer_task.done()
            await h.enqueue(stop())
            await asyncio.wait_for(h.drain(), timeout=1.0)
            assert not h.actor._writer_task.done()
        finally:
            events = await h.collect()
        assert terminal_codes(events) == ["runtime_error"]

    asyncio.run(run())


def test_interrupt_ack_without_result_is_settled_by_watchdog(monkeypatch) -> None:
    monkeypatch.setattr("core.agent_sdk.application.runner.session_actor._INTERRUPT_TIMEOUT_SECONDS", 0.01)

    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("first"))
        await h.drain()
        try:
            await h.enqueue(stop())
            for _ in range(100):
                await asyncio.sleep(0.005)
                if h.actor.is_closed:
                    break
            assert h.actor.is_closed is True
            assert h.actor.has_active_run is False
        finally:
            events = await h.collect()
        assert terminal_codes(events) == ["agent_stopped"]

    asyncio.run(run())


def test_stale_targeted_stop_does_not_kill_writer() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("first"))
        await h.drain()
        run_id = next(event.run_id for event in h._events if event.event == "message_accepted")
        interrupt_started = asyncio.Event()
        release_interrupt = asyncio.Event()

        async def blocked_interrupt() -> None:
            interrupt_started.set()
            await release_interrupt.wait()

        h.runtime.interrupt = blocked_interrupt  # type: ignore[method-assign]
        try:
            await h.enqueue(stop())
            await asyncio.wait_for(interrupt_started.wait(), timeout=1.0)
            await h.actor.enqueue(StopCommand(client_message_id="stale-stop", run_id=run_id))
            await h.runtime.emit_success_result("done")
            await h.drain()
            release_interrupt.set()
            await h.drain()
            assert h.actor._writer_task is not None
            assert not h.actor._writer_task.done()
            await h.enqueue(user_msg("second"))
            await h.drain()
            assert h.runtime.send_calls == ["first", "second"]
        finally:
            await h.collect()

    asyncio.run(run())


def test_idle_seconds_grows_while_idle() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        first = h.actor.idle_seconds
        await asyncio.sleep(0.01)
        second = h.actor.idle_seconds
        assert second >= first
        await h.actor.close()

    asyncio.run(run())


def test_force_stop_recycles_and_next_message_uses_fresh_actor() -> None:
    @dataclass
    class LaunchOptions:
        permission_mode: str = "bypassPermissions"
        model: str | None = "launch-model"

    async def run() -> None:
        ports: list[FakeRuntimePort] = []

        def runtime_factory(_session_id: str) -> FakeRuntimePort:
            port = FakeRuntimePort()
            ports.append(port)
            return port

        registry = SessionRegistry(runtime_factory=runtime_factory, options_factory=lambda _session_id: LaunchOptions())
        try:
            first = await registry.get_or_create("s-resume")
            await first.execute_control(SetPermissionModeCommand(client_request_id="mode-stop", mode="plan"))
            await first.execute_control(SetModelCommand(client_request_id="model-stop", model="chosen-model"))
            await first.enqueue(user_msg("before stop"))
            for _ in range(20):
                await asyncio.sleep(0)
            await first.stop()

            # No event-loop yielding here: the send immediately following Stop
            # must never observe the old closing actor.
            second = await registry.get_or_create("s-resume")
            await second.enqueue(user_msg("after stop"))
            for _ in range(20):
                await asyncio.sleep(0)

            assert second is not first
            assert len(ports) == 2
            assert ports[1].session.send_calls == ["after stop"]
            resumed_options = ports[1].opened_options[0]
            assert resumed_options.permission_mode == "plan"
            assert resumed_options.model == "chosen-model"
        finally:
            await registry.close_all()

    asyncio.run(run())


def test_registry_get_or_create_is_idempotent() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        registry = SessionRegistry(runtime_factory=lambda session_id: port, options_factory=lambda session_id: None)
        a = await registry.get_or_create("s-1")
        b = await registry.get_or_create("s-1")
        assert a is b
        c = await registry.get_or_create("s-2")
        assert c is not a
        await registry.close_all()

    asyncio.run(run())


# --- projection --------------------------------------------------------------


def test_project_sessions_maps_core_fields() -> None:
    rows = [
        {"session_id": "s-1", "title": "Chat A", "updated_at": 100},
        {"id": "s-2", "updated_at": 200},  # id fallback, missing title
    ]
    out = project_sessions(rows)
    assert out == [
        {"session_id": "s-1", "title": "Chat A", "updated_at": 100},
        {"session_id": "s-2", "title": "", "updated_at": 200},
    ]


def test_project_messages_maps_to_session_message_view() -> None:
    rows = [
        {
            "id": "u-1",
            "role": "user",
            "content": "hi",
        },
        {
            "sdk_uuid": "a-1",
            "role": "assistant",
            "content": "hello",
            "run_id": "r-1",
            "tool_events": [{"tool_use_id": "tu-1"}],
        },
    ]
    views = project_messages(rows)
    assert views[0].id == "u-1"
    assert views[0].role == "user"
    assert views[0].run_id is None
    assert views[1].id == "a-1"  # sdk_uuid fallback
    assert views[1].run_id == "r-1"
    assert views[1].tool_events == [{"tool_use_id": "tu-1"}]


# --- HITL: interaction broker + control commands -----------------------------

from core.agent_sdk.application.contracts import ResolveInteractionCommand
from core.agent_sdk.application.runner.sdk_runtime_port import InteractionRequest
from core.agent_sdk.permission_modes import AVAILABLE_PERMISSION_MODES


def _events_by(events: list[SseEvent], name: str) -> list[SseEvent]:
    return [e for e in events if e.event == name]


def test_permission_handler_emits_interaction_required_and_awaits_decision() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("do it"))

        # Drive the SDK callback the adapter would call from inside can_use_tool.
        request = InteractionRequest(
            tool_use_id="tu-1", kind="tool_permission", tool_name="Bash", tool_input={"command": "ls"}
        )
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()

        # An interaction_required event is emitted; the callback is still pending.
        required = _events_by(h._events, "interaction_required")
        assert len(required) == 1
        assert required[0].payload["interaction_kind"] == "tool_permission"
        assert required[0].payload["tool_name"] == "Bash"
        request_id = required[0].payload["request_id"]
        assert not decision_task.done()

        # Answer it; the awaiting callback resolves with the decision.
        await h.actor.resolve_interaction(
            ResolveInteractionCommand(request_id=request_id, kind="tool_permission", behavior="allow")
        )
        await h.drain()
        assert decision_task.done()
        assert (await decision_task).behavior == "allow"
        resolved = _events_by(h._events, "interaction_resolved")
        assert resolved[0].payload["resolution"] == "allowed"
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_resolve_redacts_dangerous_tool_input_in_event() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        request = InteractionRequest(
            tool_use_id="tu-1",
            kind="tool_permission",
            tool_name="Write",
            tool_input={"file_path": "/x", "content": "SECRET"},
        )
        handler = h.port.permission_handler
        assert handler is not None
        asyncio.create_task(handler(request))
        await h.drain()
        payload = _events_by(h._events, "interaction_required")[0].payload
        # file_path is on the safe allowlist; content is summarized, never verbatim.
        assert payload["tool_input"]["file_path"] == "/x"
        assert payload["tool_input"]["content"] == "<str>"
        assert "SECRET" not in str(payload)
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_ask_question_payload_passes_questions_through() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        questions = [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]
        request = InteractionRequest(
            tool_use_id="q-1", kind="ask_question", tool_name="AskUserQuestion", tool_input={"questions": questions}
        )
        handler = h.port.permission_handler
        assert handler is not None
        asyncio.create_task(handler(request))
        await h.drain()
        payload = _events_by(h._events, "interaction_required")[0].payload
        assert payload["interaction_kind"] == "ask_question"
        assert payload["questions"] == questions
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_stop_cancels_pending_interaction() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("do it"))
        request = InteractionRequest(tool_use_id="tu-1", kind="tool_permission", tool_name="Bash")
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()
        assert not decision_task.done()

        await h.enqueue(stop())
        await h.drain()
        # The pending interaction is cancelled (deny+interrupt) so the callback
        # returns rather than wedging, and a resolved(cancelled) is emitted.
        assert decision_task.done()
        decision = await decision_task
        assert decision.behavior == "deny"
        assert decision.interrupt is True
        resolved = _events_by(h._events, "interaction_resolved")
        assert any(e.payload["resolution"] == "cancelled" for e in resolved)
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_reconnecting_subscriber_sees_knowledge_before_pending_interaction() -> None:
    async def run() -> None:
        h = ActorHarness()
        h.port.knowledge = KnowledgeInjectOutcome.injected()
        await h.start()
        request = InteractionRequest(
            tool_use_id="tu-1",
            kind="tool_permission",
            tool_name="Bash",
            tool_input={"command": "ls"},
        )
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()

        replay = h.actor.events()
        first = await replay.__anext__()
        second = await replay.__anext__()
        third = await replay.__anext__()
        assert first.event == "runtime_state"
        assert second.payload["system_type"] == "knowledge_ready"
        assert third.event == "interaction_required"
        assert first.sequence < second.sequence < third.sequence
        await replay.aclose()
        await h.actor.close()
        await decision_task
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_reconnecting_subscriber_receives_pending_interaction() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        request = InteractionRequest(
            tool_use_id="tu-1",
            kind="tool_permission",
            tool_name="Edit",
            tool_input={"file_path": "/app-data/workspace/hello.js", "old_string": "secret"},
            title="Edit",
            description="hello.js",
        )
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()
        original = _events_by(h._events, "interaction_required")
        assert len(original) == 1
        request_id = original[0].payload["request_id"]

        replay = h.actor.events()
        assert (await replay.__anext__()).event == "runtime_state"
        assert (await replay.__anext__()).payload["system_type"] == "knowledge_none"
        restored = await replay.__anext__()
        assert restored.event == "interaction_required"
        assert restored.payload["request_id"] == request_id
        assert restored.payload["tool_name"] == "Edit"
        assert restored.payload["description"] == "hello.js"
        assert restored.payload["tool_input"]["old_string"] == "<str>"
        assert "secret" not in str(restored.payload)
        assert restored.sequence > original[0].sequence
        assert not decision_task.done()
        await replay.aclose()
        await h.actor.close()
        await decision_task
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_new_subscriber_receives_current_runtime_state() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        options = type("Options", (), {"permission_mode": "plan", "model": "claude-sonnet-5"})()
        actor = SessionActor(session_id="sess-1", runtime=port, options=options)
        await actor.start()

        first = await actor.events().__anext__()
        assert isinstance(first, SseEvent)
        assert first.event == "runtime_state"
        assert first.payload == {
            "model": "claude-sonnet-5",
            "permission_mode": "plan",
            "available_permission_modes": list(AVAILABLE_PERMISSION_MODES),
        }
        await actor.close()

    asyncio.run(run())


def test_reconnecting_subscriber_receives_latest_runtime_state() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        options = type("Options", (), {"permission_mode": "default", "model": None})()
        actor = SessionActor(session_id="sess-1", runtime=port, options=options)
        await actor.start()
        first_stream = actor.events()
        assert (await first_stream.__anext__()).payload["permission_mode"] == "default"
        await first_stream.aclose()

        await actor.enqueue(SetPermissionModeCommand(client_request_id="c1", mode="plan"))
        for _ in range(20):
            await asyncio.sleep(0)

        second_stream = actor.events()
        snapshot = await second_stream.__anext__()
        assert snapshot.payload["permission_mode"] == "plan"
        assert snapshot.payload["available_permission_modes"] == list(AVAILABLE_PERMISSION_MODES)
        await second_stream.aclose()
        await actor.close()

    asyncio.run(run())


def test_set_permission_mode_delegates_and_emits_runtime_state() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(SetPermissionModeCommand(client_request_id="c1", mode="acceptEdits"))
        await h.drain()
        assert h.runtime.permission_mode_calls == ["acceptEdits"]
        state = _events_by(h._events, "runtime_state")
        assert state[-1].payload["permission_mode"] == "acceptEdits"
        assert state[-1].payload["available_permission_modes"] == list(AVAILABLE_PERMISSION_MODES)
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_control_failure_is_reported_without_stopping_writer() -> None:
    from core.agent_sdk.application.runner.session_actor import RuntimeControlError

    async def run() -> None:
        port = FakeRuntimePort()
        options = type("Options", (), {"permission_mode": "default", "model": None})()
        actor = SessionActor(session_id="sess-1", runtime=port, options=options)
        await actor.start()
        port.session.permission_mode_error = ValueError("mode rejected")

        with pytest.raises(RuntimeControlError, match="mode rejected"):
            await actor.execute_control(SetPermissionModeCommand(client_request_id="c1", mode="acceptEdits"))

        port.session.permission_mode_error = None
        await actor.execute_control(SetPermissionModeCommand(client_request_id="c2", mode="plan"))
        assert port.session.permission_mode_calls == ["acceptEdits", "plan"]
        assert (await actor.events().__anext__()).payload["permission_mode"] == "plan"
        await actor.close()

    asyncio.run(run())


def test_set_model_delegates_and_emits_runtime_state() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(SetModelCommand(client_request_id="c1", model="claude-opus-5"))
        await h.drain()
        assert h.runtime.model_calls == ["claude-opus-5"]
        state = _events_by(h._events, "runtime_state")
        assert state[-1].payload["model"] == "claude-opus-5"
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_switch_serializes_after_pending_interaction_without_resolving_it() -> None:
    # 决策 6: a mode switch does not resolve an already-pending interaction; it
    # lands on the command queue and the pending decision is still the user's.
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        await h.enqueue(user_msg("do it"))
        request = InteractionRequest(tool_use_id="tu-1", kind="tool_permission", tool_name="Bash")
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()

        # Switch mode while the interaction is pending.
        await h.enqueue(SetPermissionModeCommand(client_request_id="c1", mode="bypassPermissions"))
        await h.drain()
        # The switch applied to the SDK, but the pending interaction is untouched.
        assert h.runtime.permission_mode_calls == ["bypassPermissions"]
        assert not decision_task.done()
        assert h.actor.has_pending_interactions

        # The user still has to answer it explicitly.
        request_id = _events_by(h._events, "interaction_required")[0].payload["request_id"]
        await h.actor.resolve_interaction(
            ResolveInteractionCommand(request_id=request_id, kind="tool_permission", behavior="deny")
        )
        await h.drain()
        assert (await decision_task).behavior == "deny"
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer

    asyncio.run(run())


def test_close_settles_pending_interactions_as_runtime_lost() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        request = InteractionRequest(tool_use_id="tu-1", kind="tool_permission", tool_name="Bash")
        handler = h.port.permission_handler
        assert handler is not None
        decision_task = asyncio.create_task(handler(request))
        await h.drain()
        await h.actor.close()
        if h._consumer is not None:
            await h._consumer
        # The pending future is settled (deny) so the callback never hangs.
        assert decision_task.done()
        assert (await decision_task).behavior == "deny"
        assert any(e.event == "interaction_resolved" and e.payload["resolution"] == "runtime_lost" for e in h._events)

    asyncio.run(run())


def test_ephemeral_run_self_closes_and_invokes_close_callback() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        closed_ids: list[str] = []

        async def close_callback(session_id: str, _actor: object) -> None:
            closed_ids.append(session_id)

        actor = SessionActor(session_id="sess-1", runtime=port, options=None, close_callback=close_callback)
        await actor.start()

        execution = await actor.start_run(ExecuteRunCommand(client_message_id="c1", text="once", ephemeral=True))
        for _ in range(20):
            await asyncio.sleep(0)
        await port.session.emit_success_result("done")
        # Let the reader consume the result and _finish_run self-close the actor.
        for _ in range(20):
            await asyncio.sleep(0)

        assert actor._closed is True
        assert port.session.disconnect_calls == 1
        assert closed_ids == ["sess-1"]
        events = [event async for event in execution.events]
        assert events[-1].event == "message_end"

    asyncio.run(run())


def test_ephemeral_failed_run_also_self_closes() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        closed_ids: list[str] = []

        async def close_callback(session_id: str, _actor: object) -> None:
            closed_ids.append(session_id)

        actor = SessionActor(session_id="sess-1", runtime=port, options=None, close_callback=close_callback)
        await actor.start()
        execution = await actor.start_run(ExecuteRunCommand(client_message_id="c1", text="once", ephemeral=True))
        for _ in range(20):
            await asyncio.sleep(0)
        await port.session.emit_failed_result()
        for _ in range(20):
            await asyncio.sleep(0)

        assert actor._closed is True
        assert port.session.disconnect_calls == 1
        assert closed_ids == ["sess-1"]
        assert [event async for event in execution.events][-1].event == "error"

    asyncio.run(run())


def test_non_ephemeral_run_stays_open() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        closed_ids: list[str] = []

        async def close_callback(session_id: str, _actor: object) -> None:
            closed_ids.append(session_id)

        actor = SessionActor(session_id="sess-1", runtime=port, options=None, close_callback=close_callback)
        await actor.start()
        execution = await actor.start_run(
            ExecuteRunCommand(client_message_id="c1", text="keep")  # ephemeral defaults False
        )
        for _ in range(20):
            await asyncio.sleep(0)
        await port.session.emit_success_result("done")
        for _ in range(20):
            await asyncio.sleep(0)

        assert actor._closed is False
        assert closed_ids == []
        await actor.close()

    asyncio.run(run())


class TestCloseIfIdle:
    def test_busy_while_service_run_active(self) -> None:
        """有在途 run(service lease 同步置位)→ False,且不动 actor。"""

        async def run() -> None:
            h = ActorHarness()
            await h.start()
            execution = await h.actor.start_run(user_msg("service", client_message_id="c1"))

            assert h.actor.has_active_service_run
            assert await h.actor.close_if_idle() is False
            assert not h.actor.is_closed

            await execution.events.aclose()
            await h.actor.close()

        asyncio.run(run())

    def test_busy_while_pending_interaction(self) -> None:
        """挂起的 HITL interaction → False。"""

        async def run() -> None:
            h = ActorHarness()
            await h.start()
            request = InteractionRequest(tool_use_id="tu-1", kind="tool_permission", tool_name="Bash")
            handler = h.port.permission_handler
            assert handler is not None
            decision_task = asyncio.create_task(handler(request))
            await h.drain()

            assert h.actor.has_pending_interactions
            assert await h.actor.close_if_idle() is False
            assert not h.actor.is_closed
            # 决断仍未被动到,只有显式 resolve 才能收敛
            assert not decision_task.done()

            await h.actor.close()
            if h._consumer is not None:
                await h._consumer

        asyncio.run(run())

    def test_idle_actor_closes_and_subsequent_start_run_raises(self) -> None:
        """空闲 → True 且已关;此后 start_run 观察 _closed 抛 RuntimeControlError。"""

        async def run() -> None:
            h = ActorHarness()
            await h.start()

            assert await h.actor.close_if_idle() is True
            assert h.actor.is_closed

            with pytest.raises(RuntimeControlError):
                await h.actor.start_run(user_msg("after", client_message_id="c2"))

        asyncio.run(run())


# --- AppEventBus 阶段 B: FIFO flip → run-state events (D4/D7) ----------------


def _recording_emitter() -> tuple[list[tuple[str, str | None, bool]], object]:
    calls: list[tuple[str, str | None, bool]] = []

    async def emit(session_id: str, tenant_id: str | None, *, is_end: bool) -> None:
        calls.append((session_id, tenant_id, is_end))

    return calls, emit


async def _settle_app_events(actor: SessionActor) -> None:
    """Drain the actor's detached app-event tasks so assertions see the flips."""
    for _ in range(20):
        if not actor._app_event_tasks:
            break
        await asyncio.sleep(0)


def test_run_flip_emits_start_then_end() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        calls, emit = _recording_emitter()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, app_event_emitter=emit)
        await actor.start()

        await actor.enqueue(user_msg("go", client_message_id="c1"))
        await asyncio.sleep(0)
        await port.session.emit_success_result("done")
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)

        assert calls == [("sess-1", None, False), ("sess-1", None, True)]
        await actor.close()

    asyncio.run(run())


def test_overlapping_runs_emit_single_start_and_single_end() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        calls, emit = _recording_emitter()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, app_event_emitter=emit)
        await actor.start()

        await actor.enqueue(user_msg("first", client_message_id="c1"))
        await port.session.emit_text("run1")
        await actor.enqueue(user_msg("second", client_message_id="c2"))
        await asyncio.sleep(0)
        await _settle_app_events(actor)
        # Second append did not re-fire: FIFO was already non-empty.
        assert calls == [("sess-1", None, False)]

        await port.session.emit_success_result("done1")
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)
        # run1 removed but run2 still pending → no end flip yet.
        assert calls == [("sess-1", None, False)]

        await port.session.emit_success_result("done2")
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)
        assert calls == [("sess-1", None, False), ("sess-1", None, True)]
        await actor.close()

    asyncio.run(run())


def test_end_events_carry_each_runs_tenant() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        calls, emit = _recording_emitter()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, app_event_emitter=emit)
        await actor.start()

        await actor.enqueue(SendMessageCommand(client_message_id="c1", text="one", tenant_id="tenant-a"))
        await asyncio.sleep(0)  # let the writer append run1 before its result arrives
        await port.session.emit_success_result("done1")
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)

        await actor.enqueue(SendMessageCommand(client_message_id="c2", text="two", tenant_id="tenant-b"))
        await asyncio.sleep(0)  # let the writer append run2 before its result arrives
        await port.session.emit_success_result("done2")
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)

        assert calls == [
            ("sess-1", "tenant-a", False),
            ("sess-1", "tenant-a", True),
            ("sess-1", "tenant-b", False),
            ("sess-1", "tenant-b", True),
        ]
        await actor.close()

    asyncio.run(run())


def test_send_failure_emits_end_after_start() -> None:
    async def run() -> None:
        port = FakeRuntimePort()
        calls, emit = _recording_emitter()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None, app_event_emitter=emit)
        await actor.start()

        async def failing_send(user_input) -> None:
            raise RuntimeError("send exploded")

        port.session.send = failing_send  # type: ignore[method-assign]

        await actor.enqueue(user_msg("go", client_message_id="c1"))
        for _ in range(20):
            await asyncio.sleep(0)
        await _settle_app_events(actor)

        # append (start) then the except-pop (end) — the failed run never became head.
        assert calls == [("sess-1", None, False), ("sess-1", None, True)]
        await actor.close()

    asyncio.run(run())


def test_no_emitter_degrades_to_noop() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()
        assert h.actor._app_event_emitter is None

        await h.enqueue(user_msg("go"))
        await h.runtime.emit_success_result("done")
        events = await h.collect()

        assert terminal_codes(events) == ["completed"]
        assert h.actor._app_event_tasks == set()

    asyncio.run(run())


def test_close_drains_pending_app_event_tasks() -> None:
    """P2 teardown drain: close() awaits a detached end-flip emitter instead of leaking it."""

    async def run() -> None:
        port = FakeRuntimePort()
        started = asyncio.Event()
        gate = asyncio.Event()
        completed = asyncio.Event()

        async def slow_emit(session_id: str, tenant_id: str | None, *, is_end: bool) -> None:
            started.set()
            await gate.wait()
            completed.set()

        actor = SessionActor(session_id="sess-1", runtime=port, options=None, app_event_emitter=slow_emit)
        await actor.start()

        actor._emit_run_state_change(None, is_end=True)
        await started.wait()  # the emitter coroutine is now blocked on ``gate``

        close_task = asyncio.create_task(actor.close())
        for _ in range(20):
            await asyncio.sleep(0)
        # close() must wait for the in-flight emitter, not return past it.
        assert not close_task.done()

        gate.set()
        await close_task

        assert completed.is_set()
        assert actor._app_event_tasks == set()

    asyncio.run(run())

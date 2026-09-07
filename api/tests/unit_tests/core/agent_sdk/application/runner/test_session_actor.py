"""SessionActor state-machine contract tests (Task 4, architecture §6.2/§6.3).

Everything runs on a deterministic in-memory fake runtime — no real
``claude_agent_sdk``, no sleeps. The fake exposes controllable ``emit_*`` hooks
and observable counters (``output_reader_count``, ``send_calls``,
``interrupt_calls``) so every concurrency guarantee is asserted explicitly.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from core.agent_sdk.application.contracts import SendMessageCommand, SseEvent, StopCommand
from core.agent_sdk.application.runner.message_projection import project_messages, project_sessions
from core.agent_sdk.application.runner.sdk_runtime_port import (
    SdkMessage,
    SdkResult,
    SdkSystemNotice,
    SdkTextDelta,
    SdkToolEvent,
)
from core.agent_sdk.application.runner.session_actor import _PING, SessionActor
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
        self.interrupt_calls = 0
        self.disconnect_calls = 0

    async def send(self, text: str) -> None:
        self.send_calls.append(text)

    def messages(self) -> AsyncIterator[SdkMessage]:
        self.output_reader_count += 1

        async def _gen() -> AsyncIterator[SdkMessage]:
            while True:
                item = await self._queue.get()
                if item is self._closed:
                    return
                assert isinstance(item, (SdkTextDelta, SdkToolEvent, SdkResult, SdkSystemNotice))
                yield item

        return _gen()

    async def interrupt(self) -> None:
        self.interrupt_calls += 1

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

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

    async def open(self, session_id: str, options: object) -> FakeRuntimeSession:
        self.open_calls += 1
        return self.session


class ActorHarness:
    """Drives a SessionActor against a FakeRuntimeSession deterministically.

    ``collect`` pumps the actor's event stream until each in-flight Run has
    reached a terminal event, then closes the underlying stream so the reader
    task can finish.
    """

    def __init__(self) -> None:
        self.port = FakeRuntimePort()
        self.actor = SessionActor(session_id="sess-1", runtime=self.port, options=None)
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


# --- supporting coverage -----------------------------------------------------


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


def test_first_event_is_message_accepted() -> None:
    async def run() -> None:
        h = ActorHarness()
        await h.start()

        await h.enqueue(user_msg("hello"))
        await h.runtime.emit_text("hi")
        await h.runtime.emit_success_result("hi")

        events = await h.collect()
        assert events[0].event == "message_accepted"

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


def test_two_concurrent_subscribers_each_receive_all_events() -> None:
    """B-2 root-fix: two SSE connections subscribing the same session must EACH
    receive the full event stream (broadcast), not split it (queue partition)."""

    async def run() -> None:
        port = FakeRuntimePort()
        actor = SessionActor(session_id="sess-1", runtime=port, options=None)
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

        await actor.enqueue(user_msg("go"))
        await asyncio.sleep(0)
        await port.session.emit_text("Hel")
        await port.session.emit_text("lo")
        await port.session.emit_success_result("ok")
        for _ in range(20):
            await asyncio.sleep(0)

        await actor.close()
        await asyncio.wait_for(task_a, timeout=2)
        await asyncio.wait_for(task_b, timeout=2)

        # Neither subscriber is starved: both see the same full sequence.
        assert text_of(a) == "Hello"
        assert text_of(b) == "Hello"
        assert [e.event for e in a] == [e.event for e in b]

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
        systems = [e for e in events if e.event == "system"]
        assert len(systems) == 1
        assert systems[0].payload["system_type"] == "task_started"
        assert systems[0].payload["data"]["task_id"] == "t-1"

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
        # Idle: the first item must be a ping (not a stream end).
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
            "created_at": 10,
        },
        {
            "sdk_uuid": "a-1",
            "role": "assistant",
            "content": "hello",
            "created_at": 20,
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

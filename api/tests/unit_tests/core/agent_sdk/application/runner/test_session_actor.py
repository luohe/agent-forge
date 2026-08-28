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
    SdkTextDelta,
    SdkToolEvent,
)
from core.agent_sdk.application.runner.session_actor import SessionActor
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
                assert isinstance(item, (SdkTextDelta, SdkToolEvent, SdkResult))
                yield item

        return _gen()

    async def interrupt(self) -> None:
        self.interrupt_calls += 1

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

    # -- test-side emit hooks -------------------------------------------------
    async def emit_text(self, text: str, *, uuid: str | None = None) -> None:
        await self._queue.put(SdkTextDelta(text=text, uuid=uuid, sdk_session_id="sdk-123"))

    async def emit_tool(self, tool_use_id: str, name: str = "Read") -> None:
        await self._queue.put(
            SdkToolEvent(kind="tool_use", tool_use_id=tool_use_id, name=name, sdk_session_id="sdk-123")
        )

    async def emit_success_result(self, text: str = "") -> None:
        await self._queue.put(
            SdkResult(status="success", result_text=text, metadata={"model": "opus"}, sdk_session_id="sdk-123")
        )

    async def emit_aborted_result(self) -> None:
        await self._queue.put(SdkResult(status="aborted", sdk_session_id="sdk-123"))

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

"""SessionActor — the per-Session concurrency state machine (architecture §6.2/§6.3).

One actor owns one Session's SDK conversation. It runs two long-lived
coroutines over a single :class:`~core.agent_sdk.application.runner.sdk_runtime_port.RuntimeSession`:

- **input writer** (``_writer_loop``): serially consumes an in-memory
  ``asyncio.Queue`` of commands and calls ``runtime.send()`` /
  ``runtime.interrupt()`` in arrival order. Mid-turn messages are supported —
  they queue behind the current one and start a new Run when dequeued.
- **output reader** (``_reader_loop``): the *single* consumer of
  ``runtime.messages()`` for the whole Session lifetime (one client, one
  reader — §6.1). It projects each SDK message to an SSE event.

Run model: each user message opens a new Run (fresh ``run_id``). A Run ends on
exactly one terminal — ``message_end`` (success) or ``error`` (failure / Stop).

Stop semantics (§6.3): a Stop records the active Run's id as "aborting", calls
``interrupt()``, and the reader then **drops every text/thought of that aborting
Run** until its aborted ``SdkResult`` arrives, at which point a neutral
``agent_stopped`` terminal is emitted. The Session is retained and keeps
serving later messages.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from core.agent_sdk.application.contracts import SendMessageCommand, SseEvent, StopCommand
from core.agent_sdk.application.runner import sse_events
from core.agent_sdk.application.runner.sdk_runtime_port import (
    RuntimeSession,
    SdkResult,
    SdkRuntimePort,
    SdkTextDelta,
    SdkToolEvent,
)

# Sentinel pushed on the output queue to end ``events()`` cleanly on close.
_EVENTS_DONE = object()


class SessionActor:
    """Owns one Session's writer/reader coroutines and its SSE event stream."""

    def __init__(self, session_id: str, runtime: SdkRuntimePort, options: Any = None) -> None:
        self._session_id = session_id
        self._runtime_port = runtime
        self._options = options

        self._commands: asyncio.Queue[SendMessageCommand | StopCommand] = asyncio.Queue()
        self._out: asyncio.Queue[SseEvent | object] = asyncio.Queue()

        self._session: RuntimeSession | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None

        self._sequence = 0
        self._sdk_session_id: str | None = None
        self._last_active = time.monotonic()

        # Run bookkeeping. ``_active_run_id`` is the Run currently receiving SDK
        # output; ``_aborting_run_ids`` are Runs Stopped but not yet drained to
        # their aborted result (their output is dropped). ``_run_done`` is set by
        # the reader when the active Run reaches its terminal, so the writer only
        # starts the next message's Run once the previous one has fully ended
        # (one Run at a time — no ``_active_run_id`` race between the two
        # coroutines).
        self._active_run_id: str | None = None
        self._aborting_run_ids: set[str] = set()
        self._run_done: asyncio.Event = asyncio.Event()
        self._run_done.set()
        self._closed = False

    # -- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        """Open the SDK session and launch the single writer + reader coroutines."""
        if self._session is not None:
            return
        self._session = await self._runtime_port.open(self._session_id, self._options)
        self._reader_task = asyncio.create_task(self._reader_loop(self._session))
        self._writer_task = asyncio.create_task(self._writer_loop(self._session))

    async def enqueue(self, command: SendMessageCommand | StopCommand) -> None:
        """Append a message or Stop to the in-memory queue (arrival-ordered)."""
        self._touch()
        await self._commands.put(command)

    def events(self) -> AsyncIterator[SseEvent]:
        """The Session's SSE event stream; ends after :meth:`close`."""

        async def _gen() -> AsyncIterator[SseEvent]:
            while True:
                item = await self._out.get()
                if item is _EVENTS_DONE:
                    return
                assert isinstance(item, SseEvent)
                yield item

        return _gen()

    async def stop(self) -> None:
        """Convenience: enqueue a Stop for the active Run."""
        await self.enqueue(StopCommand(client_message_id="internal-stop"))

    async def close(self) -> None:
        """Tear down coroutines and the SDK session; end the event stream."""
        if self._closed:
            return
        self._closed = True
        if self._writer_task is not None:
            self._writer_task.cancel()
        if self._reader_task is not None:
            self._reader_task.cancel()
        if self._session is not None:
            await self._session.disconnect()
        await self._out.put(_EVENTS_DONE)

    @property
    def idle_seconds(self) -> float:
        """Seconds since the last enqueue/activity (drives 5-min disconnect)."""
        return time.monotonic() - self._last_active

    # -- writer ---------------------------------------------------------------

    async def _writer_loop(self, session: RuntimeSession) -> None:
        """Serially apply commands: messages start Runs, Stops interrupt them."""
        while True:
            command = await self._commands.get()
            self._touch()
            if isinstance(command, StopCommand):
                await self._handle_stop(session)
            else:
                await self._handle_message(session, command)

    async def _handle_message(self, session: RuntimeSession, command: SendMessageCommand) -> None:
        # Wait for the previous Run to reach its terminal before starting a new
        # one, so only one Run is active at a time and the reader never sees a
        # ``_active_run_id`` that was swapped out from under it.
        await self._run_done.wait()
        run_id = uuid.uuid4().hex
        self._active_run_id = run_id
        self._run_done.clear()
        await self._emit(
            sse_events.message_accepted(
                session_id=self._session_id,
                run_id=run_id,
                client_message_id=command.client_message_id,
                sequence=self._next_seq(),
                sdk_session_id=self._sdk_session_id,
            )
        )
        await session.send(command.text)

    async def _handle_stop(self, session: RuntimeSession) -> None:
        run_id = self._active_run_id
        if run_id is None:
            return  # nothing in flight; a Stop with no active Run is a no-op
        self._aborting_run_ids.add(run_id)
        await session.interrupt()

    # -- reader ---------------------------------------------------------------

    async def _reader_loop(self, session: RuntimeSession) -> None:
        """The single output reader: project SDK messages to SSE for the whole Session."""
        async for message in session.messages():
            self._touch()
            if self._sdk_session_id is None and message.sdk_session_id:
                self._sdk_session_id = message.sdk_session_id
            await self._project(message)

    async def _project(self, message: SdkTextDelta | SdkToolEvent | SdkResult) -> None:
        run_id = self._active_run_id
        aborting = run_id in self._aborting_run_ids

        if isinstance(message, SdkResult):
            await self._finish_run(message, run_id, aborting)
            return

        # Text/thought belonging to an aborting Run is dropped (not pushed).
        if aborting:
            return

        if isinstance(message, SdkTextDelta):
            await self._emit(
                sse_events.message_delta(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    text=message.text,
                    sdk_session_id=self._sdk_session_id,
                    sdk_uuid=message.uuid,
                )
            )
        elif isinstance(message, SdkToolEvent):
            await self._emit(
                sse_events.agent_thought(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    tool_event={
                        "kind": message.kind,
                        "tool_use_id": message.tool_use_id,
                        "name": message.name,
                        "payload": message.payload,
                    },
                    sdk_session_id=self._sdk_session_id,
                    sdk_uuid=message.uuid,
                )
            )

    async def _finish_run(self, result: SdkResult, run_id: str | None, aborting: bool) -> None:
        """Emit the single terminal for the current Run and clear active state."""
        if aborting or result.status == "aborted":
            if run_id is not None:
                self._aborting_run_ids.discard(run_id)
            await self._emit(
                sse_events.agent_stopped(
                    session_id=self._session_id,
                    run_id=run_id or "",
                    sequence=self._next_seq(),
                    sdk_session_id=self._sdk_session_id,
                )
            )
        else:
            await self._emit(
                sse_events.message_end(
                    session_id=self._session_id,
                    run_id=run_id or "",
                    sequence=self._next_seq(),
                    metadata=result.metadata,
                    sdk_session_id=self._sdk_session_id,
                    sdk_uuid=result.uuid,
                )
            )
        self._active_run_id = None
        self._run_done.set()  # release the writer to start the next Run

    # -- helpers --------------------------------------------------------------

    async def _emit(self, event: SseEvent) -> None:
        await self._out.put(event)

    def _next_seq(self) -> int:
        seq = self._sequence
        self._sequence += 1
        return seq

    def _touch(self) -> None:
        self._last_active = time.monotonic()

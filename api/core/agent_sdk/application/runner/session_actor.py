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
from collections import deque
from collections.abc import AsyncIterator
from typing import Any

from core.agent_sdk.application.contracts import SendMessageCommand, SseEvent, StopCommand
from core.agent_sdk.application.runner import sse_events
from core.agent_sdk.application.runner.sdk_runtime_port import (
    RuntimeSession,
    SdkResult,
    SdkRuntimePort,
    SdkSystemNotice,
    SdkTextDelta,
    SdkToolEvent,
)

# Sentinel pushed on the output queue to end ``events()`` cleanly on close.
_EVENTS_DONE = object()

# Sentinel yielded by ``events()`` when the stream is idle for ``ping_interval``
# seconds, so the transport can emit an SSE ``: ping`` heartbeat. The ping is
# generated INSIDE the generator: doing the timeout here (rather than the caller
# wrapping ``__anext__()`` in ``asyncio.wait_for``) means a timeout never cancels
# the generator's ``queue.get()`` — cancelling it would throw into the generator
# and terminate the stream after the first ping (the bug that made the events
# channel drop every ping_interval).
_PING = object()


class SessionActor:
    """Owns one Session's writer/reader coroutines and its SSE event stream."""

    def __init__(self, session_id: str, runtime: SdkRuntimePort, options: Any = None) -> None:
        self._session_id = session_id
        self._runtime_port = runtime
        self._options = options

        self._commands: asyncio.Queue[SendMessageCommand | StopCommand] = asyncio.Queue()
        # Per-subscriber broadcast: each events() subscription gets its own queue,
        # and _emit fans out to all of them. A single shared queue would let
        # concurrent subscribers (multiple SSE connections on one session — the
        # events long-poll, plus any onlookers) steal each other's events
        # (asyncio.Queue.get wakes only one waiter). The set is the subscriber
        # registry; close() and _emit iterate a snapshot so mutation during
        # iteration is safe.
        self._subscribers: set[asyncio.Queue[SseEvent | object]] = set()

        self._session: RuntimeSession | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None

        self._sequence = 0
        self._sdk_session_id: str | None = None
        self._last_active = time.monotonic()

        # Run bookkeeping. The SDK/CLI processes turns strictly sequentially
        # (turn1 all messages -> turn1 ResultMessage -> turn2 ...), so the reader
        # attributes output to the OLDEST run that has not yet reached its
        # terminal — the head of this FIFO. The writer appends a run_id per
        # message WITHOUT waiting for the previous run to finish (mid-turn: the
        # message is injected to the SDK immediately, not queued behind the
        # current run), which is what lets a user send while a tool is running.
        # ``_aborting_run_ids`` are Runs Stopped but not yet drained to their
        # aborted result (their output is dropped).
        self._pending_run_ids: deque[str] = deque()
        self._aborting_run_ids: set[str] = set()
        self._closed = False

        # Set whenever no run is in flight (``_pending_run_ids`` empty). A graceful
        # drain (before a config-save container rebuild) awaits this to know the
        # active run has reached its terminal — cleared when a run starts, set
        # again in ``_finish_run`` when the last pending run pops. Starts set: a
        # fresh actor has no active run.
        self._idle_event = asyncio.Event()
        self._idle_event.set()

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

    def events(self, ping_interval: float | None = None) -> AsyncIterator[SseEvent | object]:
        """One subscriber's SSE event stream; ends after :meth:`close`.

        Each call registers its own queue and fans out from :meth:`_emit`, so
        concurrent subscribers (multiple SSE connections on the same session)
        each receive the full stream. The subscription is unregistered when the
        generator is closed (connection dropped / GC) via try/finally, so a
        disconnected client never leaks its queue.

        When ``ping_interval`` is set, an idle stream yields the :data:`_PING`
        sentinel every ``ping_interval`` seconds so the transport can emit a
        heartbeat. The timeout is handled here (not by the caller cancelling
        ``__anext__``) so it never terminates the generator.
        """
        queue: asyncio.Queue[SseEvent | object] = asyncio.Queue()
        self._subscribers.add(queue)

        async def _gen() -> AsyncIterator[SseEvent | object]:
            try:
                while True:
                    if ping_interval is None:
                        item = await queue.get()
                    else:
                        try:
                            item = await asyncio.wait_for(queue.get(), timeout=ping_interval)
                        except TimeoutError:
                            yield _PING
                            continue
                    if item is _EVENTS_DONE:
                        return
                    assert isinstance(item, SseEvent)
                    yield item
            finally:
                self._subscribers.discard(queue)

        return _gen()

    async def stop(self) -> None:
        """Convenience: enqueue a Stop for the active Run."""
        await self.enqueue(StopCommand(client_message_id="internal-stop"))

    async def drain(self, timeout: float) -> bool:
        """Gracefully interrupt the in-flight Run and wait for its terminal.

        Used before a config-save container rebuild tears this actor's container
        down: interrupting here lets the reader emit a neutral ``agent_stopped``
        over the live events stream (partial answer kept) instead of the stream
        being hard-cut mid-reply. Returns ``True`` if the session reached idle
        (no run in flight) within ``timeout``, ``False`` if it timed out.

        No-op fast path when nothing is running. Bounded by ``timeout`` so a
        stuck run never blocks teardown — the caller proceeds to destroy either
        way (best-effort). Never closes the actor or its subscribers: the
        ``agent_stopped`` frame still has to fan out before the container dies.
        """
        if not self.has_active_run:
            return True
        await self.stop()
        try:
            await asyncio.wait_for(self._idle_event.wait(), timeout)
        except TimeoutError:
            return False
        return True

    @property
    def has_active_run(self) -> bool:
        """True while at least one Run has not yet reached its terminal."""
        return bool(self._pending_run_ids)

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
        for queue in list(self._subscribers):
            await queue.put(_EVENTS_DONE)

    @property
    def idle_seconds(self) -> float:
        """Seconds since the last enqueue/activity (drives 5-min disconnect)."""
        return time.monotonic() - self._last_active

    @property
    def subscriber_count(self) -> int:
        """Number of live event subscribers (SSE connections) on this session."""
        return len(self._subscribers)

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
        # Mid-turn: do NOT wait for the previous run's terminal. Append this run
        # to the pending FIFO and inject the message to the SDK right away — the
        # CLI interleaves it as a new turn and processes turns in order, so the
        # reader (which reads the FIFO head) still attributes each event to the
        # right run. This is what lets a user send while a tool is still running.
        run_id = uuid.uuid4().hex
        self._pending_run_ids.append(run_id)
        self._idle_event.clear()  # a run is now in flight; drain must wait for it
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
        # Stop targets the run currently producing output (the FIFO head).
        run_id = self._pending_run_ids[0] if self._pending_run_ids else None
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

    async def _project(self, message: SdkTextDelta | SdkToolEvent | SdkResult | SdkSystemNotice) -> None:
        # System notices are not tied to a run (init / task_* / rate_limit / ...):
        # emit straight through, unaffected by run bookkeeping or aborting state.
        if isinstance(message, SdkSystemNotice):
            await self._emit(
                sse_events.system_notice(
                    session_id=self._session_id,
                    sequence=self._next_seq(),
                    system_type=message.system_type,
                    data=message.data,
                    sdk_session_id=self._sdk_session_id or message.sdk_session_id,
                    sdk_uuid=message.uuid,
                    parent_tool_use_id=message.parent_tool_use_id,
                )
            )
            return

        # The current run is the oldest not-yet-finished one (FIFO head): the SDK
        # emits a turn's output in full before the next turn's, so the head is the
        # run this output belongs to. None only if output arrives with no pending
        # run (defensive — should not happen for a well-formed stream).
        run_id = self._pending_run_ids[0] if self._pending_run_ids else None

        if isinstance(message, SdkResult):
            consumes_pending_run = message.origin_kind in (None, "human")
            result_run_id = run_id if consumes_pending_run else None
            aborting = result_run_id in self._aborting_run_ids
            await self._finish_run(message, result_run_id, aborting, consumes_pending_run)
            return

        aborting = run_id in self._aborting_run_ids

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
                    message_id=message.message_id,
                    parent_tool_use_id=message.parent_tool_use_id,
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
                    message_id=message.message_id,
                    parent_tool_use_id=message.parent_tool_use_id,
                )
            )

    async def _finish_run(
        self, result: SdkResult, run_id: str | None, aborting: bool, consumes_pending_run: bool
    ) -> None:
        """Emit a terminal and clear FIFO state only when it belongs to a user Run."""
        if aborting or result.status == "aborted":
            if run_id is not None:
                self._aborting_run_ids.discard(run_id)
            await self._emit(
                sse_events.agent_stopped(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    sdk_session_id=self._sdk_session_id,
                )
            )
        elif result.status == "failed":
            await self._emit(
                sse_events.error(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    code=sse_events.SDK_RESULT_ERROR_CODE,
                    status=result.metadata.get("api_error_status") or sse_events.SDK_RESULT_ERROR_STATUS,
                    message="Claude runtime request failed",
                    sdk_session_id=self._sdk_session_id,
                    sdk_uuid=result.uuid,
                )
            )
        else:
            await self._emit(
                sse_events.message_end(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    metadata=result.metadata,
                    sdk_session_id=self._sdk_session_id,
                    sdk_uuid=result.uuid,
                )
            )
        # This run reached its terminal: pop it off the FIFO so the next
        # pending run (if any) becomes the head the reader attributes to.
        if consumes_pending_run and run_id is not None and self._pending_run_ids and self._pending_run_ids[0] == run_id:
            self._pending_run_ids.popleft()
        # Autonomous turns never make a pending user Run idle. Only signal after a
        # user-bound result consumed the final FIFO entry (or no Run ever existed).
        if consumes_pending_run and not self._pending_run_ids:
            self._idle_event.set()

    # -- helpers --------------------------------------------------------------

    async def _emit(self, event: SseEvent) -> None:
        # Fan out to every current subscriber (broadcast). Iterate a snapshot so
        # a subscriber unregistering mid-emit does not disturb the loop.
        for queue in list(self._subscribers):
            await queue.put(event)

    def _next_seq(self) -> int:
        seq = self._sequence
        self._sequence += 1
        return seq

    def _touch(self) -> None:
        self._last_active = time.monotonic()

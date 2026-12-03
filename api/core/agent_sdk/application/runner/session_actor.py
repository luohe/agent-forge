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

Stop semantics (§6.3): the public :meth:`SessionActor.stop` is a force stop.
It cancels local SDK I/O, synchronously emits ``agent_stopped`` without waiting
for an SDK ACK, then synchronously aborts the CLI and unregisters the actor so
an immediate next message resumes through a fresh session. Remaining graceful
SDK cleanup is detached by the adapter. The internal queued Stop used by
maintenance ``drain()`` remains graceful: it marks the run aborting and waits
for the SDK's aborted result while retaining the live session.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import deque
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from core.agent_sdk.application.contracts import (
    ExecuteRunCommand,
    ResolveInteractionCommand,
    RunExecution,
    RunExecutionPolicy,
    SendMessageCommand,
    SetModelCommand,
    SetPermissionModeCommand,
    SseEvent,
    StopCommand,
)
from core.agent_sdk.application.runner import sse_events
from core.agent_sdk.application.runner.app_event_bus import AppEventEmitter
from core.agent_sdk.application.runner.interaction_broker import InteractionBroker
from core.agent_sdk.application.runner.knowledge_inject import KnowledgeInjectOutcome, KnowledgeInjectStatus
from core.agent_sdk.application.runner.message_projection import project_accepted_user_message
from core.agent_sdk.application.runner.sdk_runtime_port import (
    InteractionDecision,
    InteractionRequest,
    RuntimeSession,
    SdkResult,
    SdkRuntimePort,
    SdkSystemNotice,
    SdkTextDelta,
    SdkThinkingDelta,
    SdkToolEvent,
)
from core.agent_sdk.permission_modes import (
    AVAILABLE_PERMISSION_MODES,
    LaunchPermissionMode,
    is_launch_permission_mode,
)

logger = logging.getLogger(__name__)

# Commands the writer loop applies in arrival order (control plane). The HITL
# answer (ResolveInteractionCommand) is NOT in this union: it resolves a pending
# future out of band (see ``resolve_interaction``) rather than queueing behind a
# run that may be blocking inside the callback (决策 2/8).
_ControlCommand = SetPermissionModeCommand | SetModelCommand


@dataclass(frozen=True)
class _PendingControl:
    command: _ControlCommand
    completed: asyncio.Future[None]


class RuntimeControlError(RuntimeError):
    """The live SDK client rejected a serialized runtime control command."""


class SessionBusyError(RuntimeError):
    """A Service API Run already owns this Session's run lease."""


class RunNotActiveError(RuntimeError):
    """The requested Run is not the active Service API Run."""


@dataclass(frozen=True)
class _RunSubscription:
    queue: asyncio.Queue[SseEvent | object]
    # DONE is a lifecycle signal, not consumer data. It must still end the
    # generator when a slow consumer has filled every data-queue slot.
    done: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(frozen=True)
class _StartRun:
    command: ExecuteRunCommand
    run_id: str


@dataclass(frozen=True)
class MessageCompletion:
    """Reliable attachment-claim outcome emitted independently of SSE subscribers."""

    session_id: str
    client_message_id: str
    tenant_id: str
    claim_id: str
    upload_ids: tuple[str, ...]
    outcome: Literal["committed", "failed"]


CompletionCallback = Callable[[MessageCompletion], Awaitable[None]]

# Invoked after an ephemeral actor has closed itself, so the registry can drop
# the actor from ``_actors`` without the actor holding a registry reference.
# The callback receives ``(session_id, actor)`` so the registry can skip the
# close when the map entry has since been rebuilt to a different actor —
# tearing down the replacement would kill its live CLI session.
CloseCallback = Callable[[str, "SessionActor"], Awaitable[None]]

# Invoked synchronously when the actor's reclamation eligibility may have changed
# (a run settles, a subscriber disconnects) so the registry's semi-lazy scheduler
# can recompute its next deadline. Fire-and-forget; must not block the caller.
StateChangeCallback = Callable[[], None]

# Tracks detached SDK/app-event/completion cleanup so Runner shutdown retains ownership.
CleanupCallback = Callable[[asyncio.Task[None]], None]


_QueuedCommand = SendMessageCommand | StopCommand | _ControlCommand | _PendingControl | _StartRun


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

# Graceful queued Stops (maintenance drain and legacy internal callers) still
# bound their SDK control-round-trip. Public user Stop never reaches this wait:
# it settles locally and force-recycles instead.
_INTERRUPT_TIMEOUT_SECONDS = 10.0
_ABORT_TIMEOUT_SECONDS = 5.0
# Attachment reporting must not hold the reader/writer or delay recycle. Detached
# tasks remain bounded; NodeCompletionReporter's retry budget fits inside it.
_COMPLETION_TIMEOUT_SECONDS = 20.0


class SessionActor:
    """Owns one Session's writer/reader coroutines and its SSE event stream."""

    def __init__(
        self,
        session_id: str,
        runtime: SdkRuntimePort,
        options: Any = None,
        completion_callback: CompletionCallback | None = None,
        run_queue_size: int = 256,
        close_callback: CloseCallback | None = None,
        cleanup_callback: CleanupCallback | None = None,
        state_change_callback: StateChangeCallback | None = None,
        app_event_emitter: AppEventEmitter | None = None,
    ) -> None:
        self._session_id = session_id
        self._runtime_port = runtime
        self._options = options
        self._completion_callback = completion_callback
        self._close_callback = close_callback
        self._cleanup_callback = cleanup_callback
        self._state_change = state_change_callback
        self._app_event_emitter = app_event_emitter

        self._commands: asyncio.Queue[_QueuedCommand] = asyncio.Queue()
        # Per-subscriber broadcast: each events() subscription gets its own queue,
        # and _emit fans out to all of them. A single shared queue would let
        # concurrent subscribers (multiple SSE connections on one session — the
        # events long-poll, plus any onlookers) steal each other's events
        # (asyncio.Queue.get wakes only one waiter). The set is the subscriber
        # registry; close() and _emit iterate a snapshot so mutation during
        # iteration is safe.
        self._subscribers: set[asyncio.Queue[SseEvent | object]] = set()
        self._run_queue_size = run_queue_size
        self._run_subscriptions: dict[str, _RunSubscription] = {}
        self._active_service_run_id: str | None = None
        # Leased Service runs that the writer has accepted but not yet put on the
        # SDK FIFO. Stop must still emit their terminal and attachment completion.
        self._starting_runs: dict[str, SendMessageCommand] = {}
        self._active_execution_policy: RunExecutionPolicy | None = None
        self._previous_permission_mode: LaunchPermissionMode | None = None
        self._run_start_lock = asyncio.Lock()
        # Serializes normal SDK projection with the synthetic terminal settlement
        # used when interrupt fails. This prevents a late Result from committing
        # or finishing the same run twice while the broken actor is recycled.
        self._projection_lock = asyncio.Lock()

        self._session: RuntimeSession | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._recycle_task: asyncio.Task[None] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        # Completion HTTP calls outlive reader teardown and ephemeral recycle.
        # Strong references keep them alive until their own bounded wait ends.
        self._completion_tasks: set[asyncio.Task[None]] = set()
        self._interrupt_watchdogs: dict[str, asyncio.Task[None]] = {}
        self._pending_control_futures: set[asyncio.Future[None]] = set()
        # Detached app-event publishes, retained so tests can drain them and so a
        # mid-flight task is never garbage-collected mid-await.
        self._app_event_tasks: set[asyncio.Task[None]] = set()

        self._sequence = 0
        self._sdk_session_id: str | None = None
        self._last_active = time.monotonic()

        # HITL: pending ``can_use_tool`` futures keyed by platform request_id. The
        # adapter drives ``_permission_handler`` from inside the SDK callback; the
        # answer arrives via ``resolve_interaction`` out of band (决策 8).
        self._interactions = InteractionBroker()
        # Current runtime state, surfaced via ``runtime_state`` events and mutated
        # by SetModel/SetPermissionMode control commands. Seeded from the launch
        # options so the first ``runtime_state`` reflects what the container booted
        # with; the actor only tracks the value it has applied.
        self._permission_mode: LaunchPermissionMode | None = getattr(options, "permission_mode", None)
        self._model: str | None = getattr(options, "model", None)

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
        self._pending_inputs: deque[SendMessageCommand] = deque()
        # run_id -> tenant_id, captured at append so the end flip can attribute
        # the finishing run's tenant without reading _pending_inputs (already
        # popleft by then — ADR D4 / TRD B-02).
        self._run_tenant_ids: dict[str, str | None] = {}
        self._aborting_run_ids: set[str] = set()
        # tool_use_ids of workspace imports that emitted tool_progress but have not
        # yet emitted tool_result. On Stop the SDK cancels the tool call, so no
        # tool_result will arrive; we synthesize a failure result for these so the
        # card turns red instead of staying "running" forever (T7).
        self._in_flight_imports: set[str] = set()
        # ``_closing`` rejects new work before terminal settlement releases the
        # service lease. Otherwise a queued start_run could acquire the old actor
        # in the interval between settlement and close/disconnect.
        self._closing = False
        self._closed = False
        # Registry captures runtime controls only for forced replacement. A
        # graceful config rebuild must use its newly supplied launch options.
        self._force_recycling = False
        # ``_closed`` marks teardown (coroutines cancelled, HITL settled, stream
        # ended); ``_disconnected`` separately marks that the SDK CLI subprocess
        # has actually been freed. A ``disconnect()`` failure leaves ``_closed``
        # set but ``_disconnected`` false, so a later scheduler sweep can retry
        # the disconnect without re-running teardown (see :meth:`close`).
        self._disconnected = False
        # True once a run declares this session "ephemeral" (use-and-discard): the
        # actor self-recycles at the run's terminal instead of lingering idle.
        self._ephemeral = False
        # Mid-turn injects create a second pending Run, but Claude Code may
        # ``absorbed_mid_turn`` that prompt into the active turn (no second
        # ResultMessage). Track per-run output and transcript absorb markers so
        # those orphaned Runs can be terminated instead of leaving the UI on
        # "germinating" forever with the answer attributed to the prior Run.
        self._run_output_counts: dict[str, int] = {}
        self._reconciled_absorb_count = 0
        self._knowledge = KnowledgeInjectOutcome.skipped()

        # Set whenever no run is in flight (``_pending_run_ids`` empty). A graceful
        # drain (before a config-save container rebuild) awaits this to know the
        # active run has reached its terminal — cleared when a run starts, set
        # again in ``_finish_run`` when the last pending run pops. Starts set: a
        # fresh actor has no active run.
        self._idle_event = asyncio.Event()
        self._idle_event.set()
        # Start gate for queueing ``start_run``: set while the actor can accept a
        # new Service Run (no lease, no in-flight run, no pending HITL). Any
        # busy-transition clears it so blocked callers re-check the full condition
        # under ``_run_start_lock`` instead of spinning on a stale set.
        self._start_gate = asyncio.Event()
        self._start_gate.set()

    # -- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        """Open the SDK session and launch the single writer + reader coroutines."""
        if self._session is not None:
            return
        self._session, self._knowledge = await self._runtime_port.open(
            self._session_id, self._options, permission_handler=self._permission_handler
        )
        self._reader_task = asyncio.create_task(self._reader_loop(self._session))
        self._writer_task = asyncio.create_task(self._writer_loop(self._session))
        self._writer_task.add_done_callback(self._writer_finished)

    async def enqueue(
        self, command: SendMessageCommand | StopCommand | SetPermissionModeCommand | SetModelCommand
    ) -> None:
        """Append a fire-and-forget command to the arrival-ordered queue."""
        self._ensure_writer_running()
        if self._active_execution_policy is not None and not isinstance(command, StopCommand):
            raise SessionBusyError("blocking execution policy owns this session")
        self._touch()
        await self._commands.put(command)

    async def start_run(self, command: ExecuteRunCommand | SendMessageCommand) -> RunExecution:
        """Queue for the Service lease, subscribe, then enqueue the Run.

        A Run arriving while another Run or Interaction owns the session waits
        for its terminal instead of failing fast: same-session runs then
        serialize on the writer loop in arrival order, so back-to-back service
        triggers (and any other Service caller) never see ``session_busy``.
        ``SessionBusyError`` stays for paths where queueing would be wrong
        (``enqueue`` / control while a blocking policy owns the session).
        """
        if not isinstance(command, ExecuteRunCommand):
            command = ExecuteRunCommand.model_validate(command.model_dump())
        policy = command.execution_policy
        # A run declaring the session ephemeral marks it for self-recycle at its
        # terminal. Sticky: once a session is ephemeral it stays so for its
        # remaining runs (a use-and-discard session never resumes as reusable).
        if command.ephemeral:
            self._ephemeral = True
        while True:
            async with self._run_start_lock:
                self._ensure_writer_running()
                if (
                    self._active_service_run_id is None
                    and not self.has_active_run
                    and not self.has_pending_interactions
                ):
                    run_id = uuid.uuid4().hex
                    subscription = _RunSubscription(asyncio.Queue(maxsize=self._run_queue_size))
                    self._run_subscriptions[run_id] = subscription
                    self._active_service_run_id = run_id
                    self._start_gate.clear()
                    if policy.response_mode == "blocking":
                        self._active_execution_policy = policy
                    try:
                        await self._commands.put(_StartRun(command=command, run_id=run_id))
                    except BaseException:
                        self._release_run(run_id, release_lease=True)
                        raise
                    self._touch()
                    return RunExecution(
                        run_id=run_id,
                        events=self._run_events(run_id, subscription),
                        response_mode=policy.response_mode,
                    )
            await self._start_gate.wait()
            if self._closed:
                raise RuntimeControlError("runtime session is closed")

    async def execute_control(self, command: _ControlCommand) -> None:
        """Apply a control command in queue order and report its real outcome."""
        self._ensure_writer_running()
        if self._active_execution_policy is not None:
            raise SessionBusyError("blocking execution policy owns this session")
        completed: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._pending_control_futures.add(completed)
        self._touch()
        await self._commands.put(_PendingControl(command=command, completed=completed))
        try:
            await completed
        finally:
            self._pending_control_futures.discard(completed)

    def _ensure_writer_running(self) -> None:
        if self._closing:
            raise RuntimeControlError("runtime session is closing")
        if self._closed:
            raise RuntimeControlError("runtime session is closed")
        if self._writer_task is None or self._writer_task.done():
            raise RuntimeControlError("runtime command writer is unavailable")

    def events(self, ping_interval: float | None = None) -> AsyncGenerator[SseEvent | object, None]:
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
        queue.put_nowait(self._runtime_state_event())
        queue.put_nowait(self._knowledge_event())
        for event in self._pending_interaction_events():
            queue.put_nowait(event)
        if self._closed:
            queue.put_nowait(_EVENTS_DONE)

        async def _gen() -> AsyncGenerator[SseEvent | object, None]:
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
                if self._state_change is not None:
                    self._state_change()

        return _gen()

    async def stop(self, run_id: str | None = None) -> None:
        """Immediately terminate accepted work and safely replace the SDK actor.

        User Stop is not an SDK control-round-trip. Settle local subscribers
        first, then synchronously abort the CLI. The adapter detaches any
        remaining graceful cleanup, so this method does not wait for interrupt,
        disconnect, or the stuck-run reaper before the session can be resumed.
        """
        if run_id is not None:
            active_run_id = self._pending_run_ids[0] if self._pending_run_ids else self._active_service_run_id
            if active_run_id != run_id:
                raise RunNotActiveError("target run is not active")
        if self._closed and self._disconnected:
            return
        if not self._closed and not self.has_active_run and not self.has_active_service_run and self._commands.empty():
            return

        # Reject new work before cancelling either coroutine. In particular, a
        # dead writer is a valid Stop state, not a reason to return a conflict
        # while leaving the active run and browser subscribers stranded.
        self._closing = True
        current_task = asyncio.current_task()
        for watchdog in self._interrupt_watchdogs.values():
            if watchdog is not current_task:
                watchdog.cancel()
        self._interrupt_watchdogs.clear()
        if self._writer_task is not None and self._writer_task is not current_task:
            self._writer_task.cancel()
        if self._reader_task is not None and self._reader_task is not current_task:
            self._reader_task.cancel()
        try:
            await self._settle_interrupt_failure()
        except Exception:
            # Teardown must still proceed if a subscriber/projection fails. The
            # terminal events already queued before the failure remain valid.
            logger.exception("forced Stop settlement failed sid=%s", self._session_id)
        await self._recycle("forced Stop", force=True)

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
        # Maintenance drain is intentionally graceful and retains the live
        # session; the public user Stop above is the separate force-recycle path.
        await self.enqueue(StopCommand(client_message_id="internal-drain"))
        try:
            await asyncio.wait_for(self._idle_event.wait(), timeout)
        except TimeoutError:
            return False
        return True

    @property
    def has_active_run(self) -> bool:
        """True while at least one Run has not yet reached its terminal."""
        return bool(self._pending_run_ids)

    def _note_run_added(self, run_id: str, tenant_id: str | None) -> None:
        """Append a run to the FIFO; emit a start event iff empty→non-empty (ADR D4)."""
        was_empty = not self._pending_run_ids
        self._pending_run_ids.append(run_id)
        self._run_tenant_ids[run_id] = tenant_id
        if was_empty:
            self._emit_run_state_change(tenant_id, is_end=False)

    def _note_run_removed(self, run_id: str) -> None:
        """Remove a run from the FIFO; emit an end event iff non-empty→empty (ADR D4)."""
        tenant_id = self._run_tenant_ids.pop(run_id, None)
        self._pending_run_ids.remove(run_id)
        self._cancel_interrupt_watchdog(run_id)
        if not self._pending_run_ids:
            self._emit_run_state_change(tenant_id, is_end=True)

    def _emit_run_state_change(self, tenant_id: str | None, *, is_end: bool) -> None:
        """Fire-and-forget the app event so a run's settle path never blocks.

        The end ordered pair (T2 first attempt, then T1) lives inside the injected
        emitter; the actor only signals start vs end and detaches the task.
        """
        if self._app_event_emitter is None:
            return
        task = asyncio.create_task(self._fire_app_event(tenant_id, is_end=is_end))
        self._app_event_tasks.add(task)
        task.add_done_callback(self._app_event_tasks.discard)
        if self._cleanup_callback is not None:
            self._cleanup_callback(task)

    async def _fire_app_event(self, tenant_id: str | None, *, is_end: bool) -> None:
        try:
            await self._app_event_emitter(self._session_id, tenant_id, is_end=is_end)
        except Exception:
            logger.exception("app event emit failed sid=%s is_end=%s", self._session_id, is_end)

    @property
    def is_closed(self) -> bool:
        """True once teardown ran (writer/reader cancelled, stream ended)."""
        return self._closed

    @property
    def preserve_runtime_controls(self) -> bool:
        return self._force_recycling

    @property
    def runtime_controls(self) -> tuple[LaunchPermissionMode | None, str | None]:
        return self._permission_mode, self._model

    def _update_start_gate(self) -> None:
        """Set the start gate exactly when a new Service Run could acquire."""
        if self._closing or self._closed:
            return
        if self._active_service_run_id is None and not self._pending_run_ids and not self._interactions.has_pending():
            self._start_gate.set()

    async def close(self, *, force: bool = False) -> None:
        """Tear down coroutines and the SDK session; end the event stream.

        Idempotent but retryable at the SDK layer: the teardown pass runs once
        (guarded by ``_closed``), while the SDK ``disconnect()`` is re-attempted
        by any later call if a prior attempt failed (``_disconnected`` still
        false). Forced closes instead use the adapter's synchronous abort so a
        broken graceful disconnect cannot pin the session in the registry.
        """
        force = force or self._force_recycling
        if self._closed:
            if self._session is not None and not self._disconnected:
                await self._disconnect_sdk(force=force)
            return
        self._closed = True
        self._closing = True
        current_task = asyncio.current_task()
        for watchdog in self._interrupt_watchdogs.values():
            if watchdog is not current_task:
                watchdog.cancel()
        self._interrupt_watchdogs.clear()
        # Wake queued start_run waiters so they observe ``_closed`` and raise
        # RuntimeControlError instead of waiting on a gate that will never be
        # re-set by an already-closed actor.
        self._start_gate.set()
        logger.info("actor close: sid=%s begin", self._session_id)
        # Settle every pending HITL future before tearing the client down, so no
        # callback coroutine is left awaiting a decision that can never arrive
        # (决策 8). Emitted as runtime_lost so onlookers converge.
        for pending in self._interactions.cancel_all(reason="runtime_lost"):
            await self._emit(
                sse_events.interaction_resolved(
                    session_id=self._session_id,
                    run_id=pending.run_id,
                    sequence=self._next_seq(),
                    request_id=pending.request_id,
                    resolution="runtime_lost",
                    sdk_session_id=self._sdk_session_id,
                )
            )
        if self._writer_task is not None and self._writer_task is not current_task:
            self._writer_task.cancel()
        self._fail_pending_controls(RuntimeControlError("runtime session closed before applying control"))
        if self._reader_task is not None and self._reader_task is not current_task:
            self._reader_task.cancel()
        await self._fail_run_streams(code="runtime_lost", message="Runtime session closed")
        await self._disconnect_sdk(force=force)
        for queue in list(self._subscribers):
            if force:
                try:
                    queue.put_nowait(_EVENTS_DONE)
                except asyncio.QueueFull:
                    # The SDK is already dead; a slow SSE consumer must not hold
                    # the Stop HTTP request or block same-session replacement.
                    pass
            else:
                await queue.put(_EVENTS_DONE)
        # Forced Stop owns only process death and local terminals. Detached app
        # events have their own retry/shutdown ownership and must not delay it.
        pending_app_events = list(self._app_event_tasks)
        if pending_app_events and not force:
            await asyncio.gather(*pending_app_events, return_exceptions=True)
        logger.info("actor close: sid=%s done", self._session_id)

    async def close_if_idle(self) -> bool:
        """Close the actor iff no run or interaction currently owns the session.

        Serializes with :meth:`start_run` via ``_run_start_lock`` so a delete
        cannot race a run that is just about to begin: once this returns True the
        actor is closed and a subsequent ``start_run`` observes ``_closed`` and
        raises instead of starting. Returns False when busy — an active/queued
        run or a pending interaction — leaving the actor untouched so the caller
        reports ``busy``. The busy re-check lives inside the lock, so a run
        enqueued by a concurrent ``start_run`` is never missed by the
        check-then-act that precedes it.
        """
        async with self._run_start_lock:
            if self.has_active_run or self.has_active_service_run or self.has_pending_interactions:
                return False
            await self.close()
            return True

    async def _disconnect_sdk(self, *, force: bool = False) -> None:
        """Free the SDK CLI subprocess; record success in ``_disconnected``.

        Forced abort is bounded and confirms process exit before registry removal.
        The remaining SDK cleanup is detached but tracked by the registry so
        Runner shutdown can await it. Graceful close retains its retry behavior.
        """
        if self._session is None:
            self._disconnected = True
            return
        logger.info("actor close: sid=%s disconnecting SDK session (force=%s)", self._session_id, force)
        try:
            if force:
                await asyncio.wait_for(self._session.abort(), timeout=_ABORT_TIMEOUT_SECONDS)
            else:
                await self._session.disconnect()
        except Exception:
            logger.exception("actor close: sid=%s disconnect failed, will retry", self._session_id)
            self._last_active = time.monotonic()
            return
        self._disconnected = True
        if force:
            self._start_tracked_cleanup()
        logger.info("actor close: sid=%s disconnected", self._session_id)

    def _start_tracked_cleanup(self) -> None:
        if self._session is None or (self._cleanup_task is not None and not self._cleanup_task.done()):
            return
        self._cleanup_task = asyncio.create_task(self._session.disconnect())
        self._cleanup_task.add_done_callback(self._log_cleanup_result)
        if self._cleanup_callback is not None:
            self._cleanup_callback(self._cleanup_task)

    def _log_cleanup_result(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.warning(
                "SDK cleanup after abort failed sid=%s: %s",
                self._session_id,
                error,
                exc_info=(type(error), error, error.__traceback__),
            )

    @property
    def is_disconnected(self) -> bool:
        """True once the SDK CLI subprocess has been freed (``disconnect`` done)."""
        return self._disconnected

    @property
    def run_subscriber_count(self) -> int:
        return len(self._run_subscriptions)

    @property
    def has_active_service_run(self) -> bool:
        return self._active_service_run_id is not None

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
        """Serially apply commands: messages start Runs, Stops/switches control them.

        Control commands (SetPermissionMode / SetModel) are serialized here with
        messages and Stops so a switch never races an in-flight run's ordering;
        a switch with pending interactions simply lands after them in arrival
        order (决策 6) — it does not resolve or reprice a pending decision.
        """
        while True:
            command = await self._commands.get()
            self._touch()
            if isinstance(command, _PendingControl):
                try:
                    await self._handle_control(session, command.command)
                except Exception as error:
                    if not command.completed.done():
                        command.completed.set_exception(RuntimeControlError(str(error)))
                else:
                    if not command.completed.done():
                        command.completed.set_result(None)
                continue
            if isinstance(command, StopCommand):
                await self._handle_stop(session, command.run_id)
                if self._closing:
                    return
            elif isinstance(command, (SetPermissionModeCommand, SetModelCommand)):
                await self._handle_control(session, command)
            elif isinstance(command, _StartRun):
                await self._handle_start_run(session, command)
            else:
                await self._handle_message(session, command)

    async def _handle_control(self, session: RuntimeSession, command: _ControlCommand) -> None:
        if isinstance(command, SetPermissionModeCommand):
            await self._handle_set_permission_mode(session, command)
        else:
            await self._handle_set_model(session, command)

    async def _handle_start_run(self, session: RuntimeSession, start: _StartRun) -> None:
        self._starting_runs[start.run_id] = start.command
        try:
            policy = start.command.execution_policy
            if policy.response_mode == "blocking":
                try:
                    self._previous_permission_mode = self._permission_mode or "bypassPermissions"
                    await session.set_disallowed_tools(policy.disallowed_tools)
                    if self._closing:
                        return
                    await session.set_permission_mode("dontAsk")
                except Exception as error:
                    if not self._closing:
                        await self._emit_run_error(start.run_id, code="runtime_error", message=str(error))
                        await self._poison()
                    return
            if not self._closing:
                await self._handle_message(session, start.command, run_id=start.run_id)
        finally:
            # Once Stop starts, retain a pre-FIFO command for its settlement path.
            # If the FIFO already owns it, normal completion bookkeeping applies.
            if not self._closing or start.run_id in self._pending_run_ids:
                self._starting_runs.pop(start.run_id, None)

    async def _handle_message(
        self, session: RuntimeSession, command: SendMessageCommand, *, run_id: str | None = None
    ) -> None:
        # Mid-turn: do NOT wait for the previous run's terminal. Append this run
        # to the pending FIFO and inject the message to the SDK right away — the
        # CLI interleaves it as a new turn and processes turns in order, so the
        # reader (which reads the FIFO head) still attributes each event to the
        # right run. This is what lets a user send while a tool is still running.
        run_id = run_id or uuid.uuid4().hex
        self._note_run_added(run_id, command.tenant_id)
        self._pending_inputs.append(command)
        self._run_output_counts.setdefault(run_id, 0)
        self._idle_event.clear()  # a run is now in flight; drain must wait for it
        self._start_gate.clear()  # and queued start_run callers must keep waiting
        await self._emit(
            sse_events.message_accepted(
                session_id=self._session_id,
                run_id=run_id,
                client_message_id=command.client_message_id,
                message=project_accepted_user_message(command),
                sequence=self._next_seq(),
                sdk_session_id=self._sdk_session_id,
            )
        )
        try:
            await session.send(command)
        except Exception as error:
            self._note_run_removed(run_id)
            self._pending_inputs.pop()
            self._schedule_completion_reports([(command, False)], reason="send failure")
            if run_id == self._active_service_run_id and self._active_execution_policy is not None:
                try:
                    await self._restore_execution_policy()
                except Exception as restore_error:
                    error = RuntimeControlError(f"{error}; execution policy restore failed: {restore_error}")
                    await self._emit_run_error(run_id, code="runtime_error", message=str(error))
                    await self._poison()
                    return
            await self._emit_run_error(run_id, code="runtime_error", message=str(error))
            if not self._pending_run_ids:
                self._idle_event.set()

    async def _handle_stop(self, session: RuntimeSession, target_run_id: str | None = None) -> None:
        # Stop targets the run currently producing output (the FIFO head).
        run_id = self._pending_run_ids[0] if self._pending_run_ids else None
        if run_id is None:
            # stop() validates an explicit target before enqueueing, but that Run
            # may finish while this command waits in the FIFO. The accepted Stop
            # is then an idempotent no-op, never a writer-fatal exception.
            return
        if target_run_id is not None and target_run_id != run_id:
            return  # stale queued Stop must never interrupt a newer Run
        # Block further reader output for this run, then atomically snapshot and
        # clear the imports before the first await. Otherwise a tool_progress
        # projected while we await an SSE write can add a new id which the later
        # clear() erases without ever emitting its terminal result. Direct _emit
        # calls below are not subject to _project's aborting-run filter.
        self._aborting_run_ids.add(run_id)
        in_flight_imports = tuple(self._in_flight_imports)
        self._in_flight_imports.clear()
        # The SDK cancels these tool calls, so no tool_result will arrive.
        for tool_use_id in in_flight_imports:
            await self._emit(
                sse_events.agent_thought(
                    session_id=self._session_id,
                    run_id=run_id,
                    sequence=self._next_seq(),
                    tool_event={
                        "kind": "tool_result",
                        "tool_use_id": tool_use_id,
                        "name": "",
                        "payload": {
                            "content": [{"type": "text", "text": "导入未完成"}],
                            "is_error": True,
                        },
                    },
                    sdk_session_id=self._sdk_session_id,
                )
            )
        # Cancel that run's pending interactions first: their awaiting callbacks
        # get a deny(interrupt) so the SDK is not left blocked inside can_use_tool
        # while we interrupt (决策 8). Each cancellation surfaces as a resolved.
        for pending in self._interactions.cancel_run(run_id, reason="cancelled"):
            await self._emit(
                sse_events.interaction_resolved(
                    session_id=self._session_id,
                    run_id=pending.run_id,
                    sequence=self._next_seq(),
                    request_id=pending.request_id,
                    resolution="cancelled",
                    sdk_session_id=self._sdk_session_id,
                )
            )
        try:
            await asyncio.wait_for(session.interrupt(), timeout=_INTERRUPT_TIMEOUT_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("SDK interrupt failed; recycling session actor sid=%s", self._session_id)
            try:
                await self._settle_interrupt_failure()
            except Exception:
                # Settlement is best-effort; a broken subscriber or callback must
                # never prevent the actor itself from being reclaimed.
                logger.exception("interrupt failure settlement failed sid=%s", self._session_id)
                self._closing = True
            finally:
                self._schedule_recycle("interrupt failure", force=True)
        else:
            # An ACK only proves the control request was accepted. A broken SDK
            # can still omit the aborted Result, so bound that wait as well.
            self._arm_interrupt_watchdog(run_id)

    def _arm_interrupt_watchdog(self, run_id: str) -> None:
        if self._closing or self._closed or run_id not in self._pending_run_ids:
            return

        async def _watch() -> None:
            try:
                await asyncio.sleep(_INTERRUPT_TIMEOUT_SECONDS)
                settled = await self._settle_interrupt_failure(expected_run_id=run_id)
                if settled:
                    self._schedule_recycle("interrupt result timeout", force=True)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("interrupt result watchdog failed sid=%s", self._session_id)
                self._closing = True
                self._schedule_recycle("interrupt watchdog failure", force=True)

        task = asyncio.create_task(_watch())
        previous = self._interrupt_watchdogs.get(run_id)
        if previous is not None:
            previous.cancel()
        self._interrupt_watchdogs[run_id] = task
        task.add_done_callback(lambda done, key=run_id: self._forget_interrupt_watchdog(key, done))

    def _forget_interrupt_watchdog(self, run_id: str, task: asyncio.Task[None]) -> None:
        if self._interrupt_watchdogs.get(run_id) is task:
            self._interrupt_watchdogs.pop(run_id, None)

    def _cancel_interrupt_watchdog(self, run_id: str) -> None:
        task = self._interrupt_watchdogs.pop(run_id, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _settle_interrupt_failure(self, *, expected_run_id: str | None = None) -> bool:
        """Settle the SDK FIFO and every command already accepted by HTTP.

        The projection lock serializes a late Result with this synthetic terminal.
        Attachment completion is collected here but reported by a bounded detached
        task, so network retries cannot delay terminal events or actor recycle.
        """
        if expected_run_id is None:
            # Reject new work even if a late reader currently owns the lock.
            self._closing = True
        completions: list[SendMessageCommand] = []
        async with self._projection_lock:
            if self._closed:
                return False
            if expected_run_id is not None and (self._closing or expected_run_id not in self._pending_run_ids):
                return False
            self._closing = True
            for pending in self._interactions.cancel_all(reason="cancelled"):
                await self._emit(
                    sse_events.interaction_resolved(
                        session_id=self._session_id,
                        run_id=pending.run_id,
                        sequence=self._next_seq(),
                        request_id=pending.request_id,
                        resolution="cancelled",
                        sdk_session_id=self._sdk_session_id,
                    )
                )
            while self._pending_run_ids:
                run_id = self._pending_run_ids[0]
                user_input = self._pending_inputs.popleft()
                completions.append(user_input)
                await self._emit(
                    sse_events.agent_stopped(
                        session_id=self._session_id,
                        run_id=run_id,
                        sequence=self._next_seq(),
                        sdk_session_id=self._sdk_session_id,
                    )
                )
                # _emit has already terminated the run stream. Remove its registry
                # entry so close cannot append a contradictory runtime_lost event.
                self._run_subscriptions.pop(run_id, None)
                self._aborting_run_ids.discard(run_id)
                self._run_output_counts.pop(run_id, None)
                self._note_run_removed(run_id)
                # A full subscription queue finishes with release_lease=False;
                # settlement still owns the Service lease and must release it here
                # to avoid the startup fallback emitting a second terminal.
                self._release_run(run_id, release_lease=True)

            rejected_messages = 0
            while not self._commands.empty():
                command = self._commands.get_nowait()
                if isinstance(command, _StartRun):
                    run_id = command.run_id
                    completions.append(command.command)
                    await self._emit(
                        sse_events.agent_stopped(
                            session_id=self._session_id,
                            run_id=run_id,
                            sequence=self._next_seq(),
                            sdk_session_id=self._sdk_session_id,
                        )
                    )
                    self._run_subscriptions.pop(run_id, None)
                elif isinstance(command, SendMessageCommand):
                    # The POST already returned accepted, so the optimistic user
                    # row needs a client-correlatable rejection even though no run
                    # ID or message_accepted was ever created.
                    rejected_messages += 1
                    completions.append(command)
                    await self._emit(
                        sse_events.error(
                            session_id=self._session_id,
                            run_id=None,
                            sequence=self._next_seq(),
                            code="message_rejected",
                            status=409,
                            message="Runtime stopped before accepting this message",
                            sdk_session_id=self._sdk_session_id,
                            client_message_id=command.client_message_id,
                        )
                    )
                elif isinstance(command, _PendingControl) and not command.completed.done():
                    command.completed.set_exception(RuntimeControlError("runtime session is closing"))
            # A Service run is leased before the writer registers its FIFO entry.
            # If Stop cancels the writer while it is applying the execution policy,
            # neither the FIFO nor the command queue can supply that terminal.
            startup_run_id = self._active_service_run_id
            if startup_run_id is not None:
                startup_command = self._starting_runs.pop(startup_run_id, None)
                if startup_command is not None:
                    completions.append(startup_command)
                await self._emit(
                    sse_events.agent_stopped(
                        session_id=self._session_id,
                        run_id=startup_run_id,
                        sequence=self._next_seq(),
                        sdk_session_id=self._sdk_session_id,
                    )
                )
                self._run_subscriptions.pop(startup_run_id, None)
                self._active_service_run_id = None
                self._update_start_gate()
            if rejected_messages:
                logger.warning(
                    "Rejected %d queued message(s) after interrupt failure sid=%s",
                    rejected_messages,
                    self._session_id,
                )

            self._active_execution_policy = None
            self._previous_permission_mode = None
            self._active_service_run_id = None
            self._in_flight_imports.clear()
            self._aborting_run_ids.clear()
            self._idle_event.set()
            if (state_change := self._state_change) is not None:
                state_change()
        self._schedule_failure_completions(completions)
        return True

    def _schedule_failure_completions(self, commands: list[SendMessageCommand]) -> None:
        self._schedule_completion_reports(
            [(command, False) for command in commands],
            reason="interrupt failure",
        )

    def _schedule_completion_reports(
        self,
        commands: list[tuple[SendMessageCommand, bool]],
        *,
        reason: str,
    ) -> None:
        if not commands:
            return

        async def _report() -> None:
            try:
                await asyncio.wait_for(
                    asyncio.gather(
                        *(self._report_completion(command, committed=committed) for command, committed in commands),
                        return_exceptions=True,
                    ),
                    timeout=_COMPLETION_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                logger.warning(
                    "Completion reporting timed out sid=%s reason=%s count=%d",
                    self._session_id,
                    reason,
                    len(commands),
                )
            except Exception:
                logger.exception("Completion reporting failed sid=%s reason=%s", self._session_id, reason)

        task = asyncio.create_task(_report())
        self._completion_tasks.add(task)
        task.add_done_callback(self._completion_tasks.discard)
        if self._cleanup_callback is not None:
            self._cleanup_callback(task)

    async def _recycle(self, reason: str, *, force: bool = False) -> None:
        self._force_recycling = self._force_recycling or force
        try:
            logger.info("actor recycle: sid=%s begin reason=%s force=%s", self._session_id, reason, force)
            await self.close(force=force)
            # Keep a closed-but-connected actor registered only when even the
            # requested abort could not establish that the old process died.
            if self.is_disconnected and self._close_callback is not None:
                await self._close_callback(self._session_id, self)
            logger.info(
                "actor recycle: sid=%s done disconnected=%s",
                self._session_id,
                self.is_disconnected,
            )
        except Exception:
            logger.exception("actor recycle failed sid=%s", self._session_id)

    def _schedule_recycle(self, reason: str, *, force: bool = False) -> None:
        """Close and unregister this actor without cancelling its caller."""
        if self._recycle_task is not None and not self._recycle_task.done():
            return
        self._recycle_task = asyncio.create_task(self._recycle(reason, force=force))

    async def _handle_set_permission_mode(self, session: RuntimeSession, command: SetPermissionModeCommand) -> None:
        await session.set_permission_mode(command.mode)
        self._permission_mode = command.mode
        await self._emit_runtime_state()

    async def _handle_set_model(self, session: RuntimeSession, command: SetModelCommand) -> None:
        await session.set_model(command.model)
        self._model = command.model
        await self._emit_runtime_state()

    # -- HITL interaction -----------------------------------------------------

    async def _permission_handler(self, request: InteractionRequest) -> InteractionDecision:
        """SDK ``can_use_tool`` bridge: raise a HITL request and await its answer.

        Registers a pending future, projects an ``interaction_required`` event to
        subscribers, and awaits the user's decision. The run producing the tool
        call is the FIFO head; the request is tagged with it so a Stop of that run
        cancels the interaction. Cancellation (Stop / close / SDK cancel) settles
        the future with a deny, so this coroutine always returns and never wedges
        the SDK callback.
        """
        if self._active_execution_policy is not None:
            return InteractionDecision(
                behavior="deny",
                message="Interactive approval is unavailable for blocking runs",
                interrupt=True,
            )
        run_id = self._pending_run_ids[0] if self._pending_run_ids else None
        registered = self._interactions.register(request, run_id=run_id)
        self._start_gate.clear()  # pending HITL blocks queued start_run callers
        await self._emit(
            sse_events.interaction_required(
                session_id=self._session_id,
                run_id=run_id,
                sequence=self._next_seq(),
                request_id=registered.request_id,
                interaction_kind=request.kind,
                payload=_interaction_payload(request),
                sdk_session_id=self._sdk_session_id,
            )
        )
        return await registered.pending.future

    async def resolve_interaction(self, command: ResolveInteractionCommand) -> None:
        """Answer a pending interaction out of band (not via the command queue).

        Called directly by the runner surface's answer endpoint so it resolves the
        pending future immediately, rather than queueing behind a run that is
        blocking inside the callback (决策 2 — that would deadlock). Idempotency /
        unknown-id faults propagate as :class:`InteractionError` for the transport
        to map to a domain error.
        """
        decision = InteractionDecision(
            behavior=command.behavior,
            updated_input=command.updated_input,
            permission_mode=command.permission_mode,
            message=command.message,
            interrupt=command.interrupt,
        )
        pending = self._interactions.resolve(command.request_id, decision, run_id=command.run_id)
        self._update_start_gate()
        await self._emit(
            sse_events.interaction_resolved(
                session_id=self._session_id,
                run_id=pending.run_id,
                sequence=self._next_seq(),
                request_id=pending.request_id,
                resolution="allowed" if command.behavior == "allow" else "denied",
                sdk_session_id=self._sdk_session_id,
            )
        )

    async def _emit_runtime_state(self) -> None:
        await self._emit(self._runtime_state_event())

    def _pending_interaction_events(self) -> list[SseEvent]:
        """Re-send open HITL requests to a subscriber that missed the live frame.

        A refresh drops the browser's event stream. The run is still blocked
        inside ``can_use_tool``, so the new subscriber must see the same pending
        request or the user can neither approve it nor move the session forward.
        Each replay uses a fresh sequence: the reloaded client has an empty
        watermark and would drop a repeated older sequence.
        """
        return [
            sse_events.interaction_required(
                session_id=self._session_id,
                run_id=pending.run_id,
                sequence=self._next_seq(),
                request_id=pending.request_id,
                interaction_kind=pending.request.kind,
                payload=_interaction_payload(pending.request),
                config_fingerprint=pending.config_fingerprint,
                sdk_session_id=self._sdk_session_id,
            )
            for pending in self._interactions.pending()
        ]

    def _knowledge_event(self) -> SseEvent:
        """Replay the eager-knowledge terminal state for a subscriber that missed open()."""
        outcome = self._knowledge
        if outcome.status is KnowledgeInjectStatus.INJECTED:
            return sse_events.knowledge_ready(
                session_id=self._session_id,
                sequence=self._next_seq(),
                sdk_session_id=self._sdk_session_id,
            )
        if outcome.status is KnowledgeInjectStatus.FAILED:
            return sse_events.knowledge_failed(
                session_id=self._session_id,
                sequence=self._next_seq(),
                reason=outcome.reason or "failed",
                sdk_session_id=self._sdk_session_id,
            )
        if outcome.status is KnowledgeInjectStatus.EMPTY:
            return sse_events.knowledge_failed(
                session_id=self._session_id,
                sequence=self._next_seq(),
                reason="empty",
                sdk_session_id=self._sdk_session_id,
            )
        return sse_events.knowledge_none(
            session_id=self._session_id,
            sequence=self._next_seq(),
            sdk_session_id=self._sdk_session_id,
        )

    def _runtime_state_event(self) -> SseEvent:
        return sse_events.runtime_state(
            session_id=self._session_id,
            sequence=self._next_seq(),
            model=self._model,
            permission_mode=self._permission_mode,
            available_permission_modes=list(AVAILABLE_PERMISSION_MODES),
            sdk_session_id=self._sdk_session_id,
        )

    @property
    def has_pending_interactions(self) -> bool:
        """Whether any HITL request is awaiting a decision (drives switch races)."""
        return self._interactions.has_pending()

    # -- reader ---------------------------------------------------------------

    async def _reader_loop(self, session: RuntimeSession) -> None:
        """The single output reader: project SDK messages to SSE for the whole Session."""
        try:
            async for message in session.messages():
                self._touch()
                if self._sdk_session_id is None and message.sdk_session_id:
                    self._sdk_session_id = message.sdk_session_id
                async with self._projection_lock:
                    if self._closing:
                        break
                    completion = await self._project(message)
                # Attachment completion performs network I/O. Keep it outside
                # both the projection lock and reader lifetime so neither Stop
                # settlement nor ephemeral recycle can be blocked by it.
                if completion is not None:
                    user_input, committed = completion
                    self._schedule_completion_reports([(user_input, committed)], reason="normal completion")
            if not self._closing:
                # Clean iterator exhaustion is just as fatal as a reader exception:
                # without the sole reader no accepted run can ever reach a result.
                raise RuntimeControlError("runtime message stream ended unexpectedly")
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.exception("runtime message reader failed sid=%s", self._session_id)
            # A session without its sole reader can never produce a result.
            # Stop accepting work, settle queued commands, and force a rebuild.
            self._closing = True
            if self._writer_task is not None:
                self._writer_task.cancel()
            try:
                await self._fail_run_streams(code="runtime_error", message=str(error))
            finally:
                await self._recycle("reader failure", force=True)

    async def _project(
        self, message: SdkTextDelta | SdkThinkingDelta | SdkToolEvent | SdkResult | SdkSystemNotice
    ) -> tuple[SendMessageCommand, bool] | None:
        # System notices are not tied to a run (init / task_* / rate_limit / ...):
        # emit straight through, unaffected by run bookkeeping or aborting state.
        # Claude Code reports internally-triggered mode transitions (for example,
        # EnterPlanMode) on status/init notices, so mirror those into the actor's
        # runtime snapshot before forwarding the raw notice.
        if isinstance(message, SdkSystemNotice):
            permission_mode = _permission_mode_from_notice(message)
            notice_data = message.data
            if self._active_execution_policy is not None and _raw_permission_mode_from_notice(message) == "dontAsk":
                # dontAsk is a run-scoped blocking policy, not durable session state.
                # Keep unrelated notice data while hiding the temporary mode from views.
                notice_data = dict(message.data)
                notice_data.pop("permissionMode", None)
                notice_data.pop("current_permission_mode", None)
            elif permission_mode is not None and permission_mode != self._permission_mode:
                self._permission_mode = permission_mode
                await self._emit_runtime_state()
            await self._emit(
                sse_events.system_notice(
                    session_id=self._session_id,
                    sequence=self._next_seq(),
                    system_type=message.system_type,
                    data=notice_data,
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
            completion: tuple[SendMessageCommand, bool] | None = None
            consumes_pending_run = message.origin_kind in (None, "human")
            result_run_id = run_id if consumes_pending_run else None
            aborting = result_run_id in self._aborting_run_ids
            if consumes_pending_run and self._pending_inputs:
                user_input = self._pending_inputs[0]
                committed = not aborting and message.status == "success"
                # The runtime keeps one FIFO claim per send(); EVERY human
                # Result must consume exactly one claim — including aborted or
                # failed runs. Skipping a claim on an aborted turn lets the NEXT
                # run's Result consume it, so message_committed would carry the
                # previous turn's user text onto the new run's user bubble.
                assert self._session is not None
                user_message = await self._session.current_user_message()
                # Completion ownership follows the real SDK result below, not
                # transcript visibility. When the bounded authoritative lookup
                # misses, emit no fabricated identity: message_end still closes
                # the optimistic lifecycle and reconnect/history hydration
                # supplies the committed row later.
                if committed and user_message is not None:
                    await self._emit(
                        sse_events.message_committed(
                            session_id=self._session_id,
                            run_id=result_run_id,
                            sequence=self._next_seq(),
                            client_message_id=user_input.client_message_id,
                            message=user_message,
                            sdk_session_id=self._sdk_session_id,
                        )
                    )
                completion = (user_input, committed)
                self._pending_inputs.popleft()
            await self._finish_run(message, result_run_id, aborting, consumes_pending_run)
            # A human Result closes one Claude turn. Mid-turn prompts that Claude
            # absorbed into that turn never get their own Result — reconcile now.
            if consumes_pending_run:
                await self._reconcile_absorbed_runs()
            return completion

        aborting = run_id in self._aborting_run_ids

        # Text/thought belonging to an aborting Run is dropped (not pushed).
        if aborting:
            return

        if isinstance(message, SdkTextDelta):
            if run_id is not None:
                self._run_output_counts[run_id] = self._run_output_counts.get(run_id, 0) + 1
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
            await self._reconcile_absorbed_runs()
        elif isinstance(message, SdkThinkingDelta):
            if run_id is not None:
                self._run_output_counts[run_id] = self._run_output_counts.get(run_id, 0) + 1
            await self._emit(
                sse_events.thinking_delta(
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
            await self._reconcile_absorbed_runs()
        elif isinstance(message, SdkToolEvent):
            if message.kind == "tool_progress":
                self._in_flight_imports.add(message.tool_use_id)
            elif message.kind == "tool_result":
                self._in_flight_imports.discard(message.tool_use_id)
            if run_id is not None:
                self._run_output_counts[run_id] = self._run_output_counts.get(run_id, 0) + 1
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
            await self._reconcile_absorbed_runs()

    async def _finish_run(
        self, result: SdkResult, run_id: str | None, aborting: bool, consumes_pending_run: bool
    ) -> None:
        """Restore run-scoped policy, emit terminal, then clear FIFO state."""
        if run_id is not None and run_id == self._active_service_run_id and self._active_execution_policy is not None:
            try:
                await self._restore_execution_policy()
            except Exception as error:
                await self._emit_run_error(
                    run_id,
                    code="runtime_error",
                    message=f"execution policy restore failed: {error}",
                )
                await self._poison()
                return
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
            self._note_run_removed(run_id)
            self._run_output_counts.pop(run_id, None)
        # Autonomous turns never make a pending user Run idle. Only signal after a
        # user-bound result consumed the final FIFO entry (or no Run ever existed).
        if consumes_pending_run and not self._pending_run_ids:
            self._idle_event.set()
            # The run settled and (for non-ephemeral actors) the session is now
            # drain-eligible: wake the reclaim scheduler so it can start counting
            # this actor's idle toward the reclaim threshold.
            if self._state_change is not None:
                self._state_change()
        self._update_start_gate()
        # Ephemeral sessions recycle at the terminal regardless of outcome. The
        # detached helper avoids close() cancelling the reader that is finishing
        # this run; the same rule protects interrupt-failure settlement.
        if self._ephemeral and not self._closed:
            self._schedule_recycle(f"ephemeral run terminal ({result.status})")

    async def _reconcile_absorbed_runs(self) -> None:
        """Terminate pending Runs whose prompts Claude absorbed into an earlier turn.

        Mid-turn ``send`` creates a second platform Run, but Claude Code may write
        ``queue-operation``/``absorbed_mid_turn`` and never emit a second
        ResultMessage. Without this reconciliation the absorbed Run stays the FIFO
        head (or remains queued) forever — the Preview UI shows the prior answer
        above the new user bubble stuck on germinating.
        """
        if len(self._pending_run_ids) <= 1 and self._reconciled_absorb_count == 0:
            # Still check when only the head remains after a Result promoted an
            # absorbed orphan that never produced output.
            if not self._pending_run_ids:
                return
        try:
            absorb_total = await asyncio.to_thread(self._count_transcript_absorbs)
        except Exception:
            logger.exception("Failed to read absorb markers for session %s", self._session_id)
            return
        pending_absorbs = absorb_total - self._reconciled_absorb_count
        if pending_absorbs <= 0:
            return
        for _ in range(pending_absorbs):
            orphan_index = self._find_absorbed_orphan_index()
            if orphan_index is None:
                break
            await self._complete_absorbed_orphan(orphan_index)
            self._reconciled_absorb_count += 1

    def _find_absorbed_orphan_index(self) -> int | None:
        """Prefer the newest zero-output pending Run (the mid-turn inject)."""
        if not self._pending_run_ids:
            return None
        # Walk from the tail so an active head that is still streaming is kept.
        for index in range(len(self._pending_run_ids) - 1, -1, -1):
            run_id = self._pending_run_ids[index]
            if self._run_output_counts.get(run_id, 0) == 0:
                # Never absorb-finish the sole head while it is the only pending
                # run AND we have not observed a Result that would have promoted
                # it — except when it became head after a prior Result with zero
                # output (index 0 with siblings already gone).
                if index == 0 and len(self._pending_run_ids) == 1:
                    return 0
                if index > 0:
                    return index
        return None

    async def _complete_absorbed_orphan(self, index: int) -> None:
        run_id = self._pending_run_ids[index]
        user_input = self._pending_inputs[index]
        self._note_run_removed(run_id)
        del self._pending_inputs[index]
        self._run_output_counts.pop(run_id, None)
        self._schedule_completion_reports([(user_input, True)], reason="absorbed mid-turn")
        await self._emit(
            sse_events.message_end(
                session_id=self._session_id,
                run_id=run_id,
                sequence=self._next_seq(),
                metadata={"code": sse_events.COMPLETED_CODE, "absorbed_mid_turn": True},
                sdk_session_id=self._sdk_session_id,
            )
        )
        if not self._pending_run_ids:
            self._idle_event.set()
        self._update_start_gate()

    def _count_transcript_absorbs(self) -> int:
        """Count ``absorbed_mid_turn`` markers in the Claude session transcript."""
        total = 0
        for path in _transcript_paths(self._session_id):
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    if "absorbed_mid_turn" in line:
                        total += 1
            except OSError:
                continue
        return total

    # -- helpers --------------------------------------------------------------

    async def _restore_execution_policy(self) -> None:
        session = self._session
        previous_mode = self._previous_permission_mode
        if session is None or previous_mode is None:
            raise RuntimeControlError("execution policy has no restorable session state")
        # Restore the permission mode first. If that fails the restrictive tool gate
        # remains in place until the client is disconnected by ``_poison``.
        await session.set_permission_mode(previous_mode)
        await session.set_disallowed_tools(frozenset())
        self._permission_mode = previous_mode
        self._active_execution_policy = None
        self._previous_permission_mode = None

    async def _poison(self) -> None:
        """Fail closed: make this actor permanently unavailable and disconnect it."""
        self._closed = True
        self._active_execution_policy = None
        self._previous_permission_mode = None
        self._active_service_run_id = None
        if self._session is not None:
            try:
                await self._session.disconnect()
            except Exception:
                logger.exception("Failed to disconnect poisoned Agent session %s", self._session_id)
        if self._writer_task is not None and self._writer_task is not asyncio.current_task():
            self._writer_task.cancel()
        if self._reader_task is not None and self._reader_task is not asyncio.current_task():
            self._reader_task.cancel()

    async def _report_completion(self, user_input: SendMessageCommand, *, committed: bool) -> None:
        if (
            self._completion_callback is None
            or not user_input.tenant_id
            or not user_input.claim_id
            or not user_input.attachments
        ):
            return
        completion = MessageCompletion(
            session_id=self._session_id,
            client_message_id=user_input.client_message_id,
            tenant_id=user_input.tenant_id,
            claim_id=user_input.claim_id,
            upload_ids=tuple(item.upload_id for item in user_input.attachments),
            outcome="committed" if committed else "failed",
        )
        try:
            await self._completion_callback(completion)
        except Exception:
            # Completion reporting must not kill the actor's sole SDK reader. The
            # reporter owns bounded retries and logs only opaque identifiers.
            return

    async def _emit(self, event: SseEvent) -> None:
        # Session subscribers retain their existing unbounded, lossless semantics.
        for queue in list(self._subscribers):
            await queue.put(event)
        if event.run_id is None:
            return
        subscription = self._run_subscriptions.get(event.run_id)
        if subscription is not None:
            try:
                subscription.queue.put_nowait(event)
            except asyncio.QueueFull:
                await self._overflow_run(event.run_id, subscription)
                return
        if event.event in ("message_end", "error"):
            self._finish_run_stream(event.run_id, subscription, release_lease=True)

    def _run_events(self, run_id: str, subscription: _RunSubscription) -> AsyncGenerator[SseEvent, None]:
        async def _gen() -> AsyncGenerator[SseEvent, None]:
            try:
                while True:
                    if subscription.done.is_set() and subscription.queue.empty():
                        return
                    item = await subscription.queue.get()
                    if item is _EVENTS_DONE:
                        return
                    assert isinstance(item, SseEvent)
                    yield item
            finally:
                if self._run_subscriptions.get(run_id) is subscription:
                    self._release_run(run_id, release_lease=False)

        return _gen()

    async def _overflow_run(self, run_id: str, subscription: _RunSubscription) -> None:
        while not subscription.queue.empty():
            subscription.queue.get_nowait()
        overflow = sse_events.error(
            session_id=self._session_id,
            run_id=run_id,
            sequence=self._next_seq(),
            code="run_stream_overflow",
            status=503,
            message="Run event consumer is too slow",
            sdk_session_id=self._sdk_session_id,
        )
        subscription.queue.put_nowait(overflow)
        self._finish_run_stream(run_id, subscription, release_lease=False)

    async def _emit_run_error(self, run_id: str, *, code: str, message: str) -> None:
        await self._emit(
            sse_events.error(
                session_id=self._session_id,
                run_id=run_id,
                sequence=self._next_seq(),
                code=code,
                status=503,
                message=message or "Runtime request failed",
                sdk_session_id=self._sdk_session_id,
            )
        )

    async def _fail_run_streams(self, *, code: str, message: str) -> None:
        async with self._projection_lock:
            await self._fail_run_streams_locked(code=code, message=message)

    async def _fail_run_streams_locked(self, *, code: str, message: str) -> None:
        # Include browser-only pending runs, not just Service subscriptions. A
        # terminal Service subscription may remain registered until its consumer
        # drains, so the active lease/FIFO — not subscription presence — decides
        # whether a terminal is still owed.
        run_ids = list(self._pending_run_ids)
        if self._active_service_run_id is not None and self._active_service_run_id not in run_ids:
            run_ids.append(self._active_service_run_id)
        failed_inputs = list(self._pending_inputs)
        failed_inputs.extend(
            command for run_id, command in self._starting_runs.items() if run_id not in self._pending_run_ids
        )
        self._pending_inputs.clear()
        self._starting_runs.clear()
        for run_id in run_ids:
            await self._emit_run_error(run_id, code=code, message=message)
            self._run_subscriptions.pop(run_id, None)
            self._aborting_run_ids.discard(run_id)
            self._run_output_counts.pop(run_id, None)
            if run_id in self._pending_run_ids:
                self._note_run_removed(run_id)
        self._active_service_run_id = None
        # A failed sole writer/reader must not silently strand work accepted into
        # the FIFO. Apply the same exactly-once terminal/completion ownership as
        # an interrupt failure before this actor is recycled.
        settled_run_ids = set(run_ids)
        while not self._commands.empty():
            command = self._commands.get_nowait()
            if isinstance(command, _StartRun):
                failed_inputs.append(command.command)
                if command.run_id not in settled_run_ids:
                    await self._emit_run_error(command.run_id, code=code, message=message)
                    settled_run_ids.add(command.run_id)
                self._run_subscriptions.pop(command.run_id, None)
                if command.run_id in self._pending_run_ids:
                    self._note_run_removed(command.run_id)
            elif isinstance(command, SendMessageCommand):
                failed_inputs.append(command)
                await self._emit(
                    sse_events.error(
                        session_id=self._session_id,
                        run_id=None,
                        sequence=self._next_seq(),
                        code="message_rejected",
                        status=503,
                        message=message,
                        client_message_id=command.client_message_id,
                    )
                )
            elif isinstance(command, _PendingControl) and not command.completed.done():
                command.completed.set_exception(RuntimeControlError(message))
        if not self._pending_run_ids:
            self._idle_event.set()
        if failed_inputs:
            self._schedule_completion_reports(
                [(command, False) for command in failed_inputs], reason=f"run failure: {code}"
            )
        self._update_start_gate()

    def _finish_run_stream(self, run_id: str, subscription: _RunSubscription | None, *, release_lease: bool) -> None:
        if subscription is not None and self._run_subscriptions.get(run_id) is subscription:
            subscription.done.set()
            try:
                subscription.queue.put_nowait(_EVENTS_DONE)
            except asyncio.QueueFull:
                # The done Event above ends the generator after it drains the
                # remaining data; a full queue must never kill the writer.
                pass
        if release_lease and self._active_service_run_id == run_id:
            self._active_service_run_id = None
        self._update_start_gate()

    def _release_run(self, run_id: str, *, release_lease: bool) -> None:
        subscription = self._run_subscriptions.pop(run_id, None)
        if subscription is not None:
            subscription.done.set()
            try:
                subscription.queue.put_nowait(_EVENTS_DONE)
            except asyncio.QueueFull:
                pass
        if release_lease and self._active_service_run_id == run_id:
            self._active_service_run_id = None
        self._update_start_gate()

    def _writer_finished(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            error = RuntimeControlError("runtime command writer stopped")
        else:
            cause = task.exception()
            error = RuntimeControlError(str(cause) if cause is not None else "runtime command writer stopped")
            if cause is not None:
                logger.error(
                    "runtime command writer failed sid=%s",
                    self._session_id,
                    exc_info=(type(cause), cause, cause.__traceback__),
                )
            if cause is not None:
                self._closing = True
                if self._reader_task is not None:
                    self._reader_task.cancel()

                async def fail_and_recycle() -> None:
                    try:
                        await self._fail_run_streams(code="runtime_error", message=str(error))
                    except Exception:
                        logger.exception("writer failure stream settlement failed sid=%s", self._session_id)
                    finally:
                        await self._recycle("writer failure", force=True)

                self._recycle_task = asyncio.create_task(fail_and_recycle())
        self._fail_pending_controls(error)

    def _fail_pending_controls(self, error: RuntimeControlError) -> None:
        for completed in list(self._pending_control_futures):
            if not completed.done():
                completed.set_exception(error)

    def _next_seq(self) -> int:
        seq = self._sequence
        self._sequence += 1
        return seq

    def _touch(self) -> None:
        self._last_active = time.monotonic()


# Tool-input keys safe to surface in an interaction card. Anything else is
# summarized rather than sent verbatim, so a Bash command or a Write body does
# not leak a secret into the SSE stream / client logs (决策 8 日志纪律). The
# front-end shows title/display_name/description as the primary prompt text.
_SAFE_TOOL_INPUT_KEYS = frozenset({"command", "description", "path", "file_path", "url", "pattern", "query", "plan"})


def _raw_permission_mode_from_notice(message: SdkSystemNotice) -> object | None:
    if message.system_type == "status":
        return message.data.get("permissionMode")
    if message.system_type == "init":
        return message.data.get("current_permission_mode")
    return None


def _permission_mode_from_notice(message: SdkSystemNotice) -> LaunchPermissionMode | None:
    """Extract a validated durable permission-mode update from a system notice."""
    candidate = _raw_permission_mode_from_notice(message)
    return candidate if is_launch_permission_mode(candidate) else None


def _interaction_payload(request: InteractionRequest) -> dict[str, Any]:
    """Build the kind-specific, redacted SSE payload for an interaction (§3.1).

    ``tool_permission`` surfaces the tool name plus a redacted view of the input
    and the SDK-provided prompt text. ``ask_question`` passes the questions
    through (they are model-authored prompts, not user secrets). ``exit_plan``
    passes the plan text. The raw tool input is never emitted verbatim.
    """
    if request.kind == "ask_question":
        return {"questions": request.tool_input.get("questions", [])}
    if request.kind == "exit_plan":
        return {"plan": request.tool_input.get("plan", "")}
    return {
        "tool_name": request.tool_name,
        "tool_input": _redact_tool_input(request.tool_input),
        "title": request.title,
        "display_name": request.display_name,
        "description": request.description,
        "blocked_path": request.blocked_path,
        "suggestions_available": request.suggestions_available,
    }


def _redact_tool_input(tool_input: dict[str, Any]) -> dict[str, Any]:
    """Keep only the small allowlist of display-safe keys; summarize the rest."""
    redacted: dict[str, Any] = {}
    for key, value in tool_input.items():
        if key in _SAFE_TOOL_INPUT_KEYS and isinstance(value, str):
            redacted[key] = value
        else:
            redacted[key] = f"<{type(value).__name__}>"
    return redacted


def _transcript_paths(session_id: str) -> list[Path]:
    """Locate a session's Claude transcript file(s) under the SDK config dir.

    The Node serves one App, so in practice there is a single project directory;
    the glob stays tolerant of the SDK's per-project layout. A missing config or
    projects dir yields no paths (transcript absent — delete is idempotent).
    """
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", "/app-data/claude"))
    projects = config / "projects"
    if not projects.is_dir():
        return []
    return list(projects.glob(f"*/{session_id}.jsonl"))


def unlink_transcripts(session_id: str) -> None:
    """Idempotently delete a session's transcript file(s); missing = success.

    The caller MUST have already closed the actor (freed the SDK CLI subprocess)
    so no writer can re-create the file mid-delete. A non-``FileNotFoundError``
    ``OSError`` (permissions, I/O) propagates so the HTTP surface maps it to
    ``session_delete_failed`` and the Catalog keeps its ``deleting`` state for
    retry.
    """
    for path in _transcript_paths(session_id):
        try:
            path.unlink()
        except FileNotFoundError:
            continue

"""SessionRegistry — the per-node map of live :class:`SessionActor` instances.

One actor per Session id, created lazily and reused. The factories keep the
registry backend-agnostic: ``runtime_factory`` yields the
:class:`~core.agent_sdk.application.runner.sdk_runtime_port.SdkRuntimePort` for a
Session and ``options_factory`` its opaque launch options (Task 5 supplies the
real ones). A lock guards create-or-get so two concurrent callers never open two
SDK sessions for the same id.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.runner.app_event_bus import (
    AppEventBus,
    AppEventEmitter,
    AppEventReporter,
    AppRuntimeEvent,
    AppRuntimeRole,
    InProcessAppEventBus,
)
from core.agent_sdk.application.runner.sdk_runtime_port import SdkRuntimePort
from core.agent_sdk.application.runner.session_actor import (
    CompletionCallback,
    RuntimeControlError,
    SessionActor,
    unlink_transcripts,
)
from core.agent_sdk.application.runner.trigger_instruction_store import TriggerInstructionStore

logger = logging.getLogger(__name__)

# A sequential close of every live actor in a freshly archived partition (SDK CLI
# disconnect per session) exceeds the node→runner JSON budget and the control
# plane then answers 500. Deletes run concurrently, each capped, and the batch
# stops taking new work before that budget so a hung disconnect is skipped for
# the maintenance retry instead of failing the whole clear.
_DELETE_MANY_CONCURRENCY = 8
_DELETE_MANY_SESSION_TIMEOUT_SECONDS = 6.0
_DELETE_MANY_BUDGET_SECONDS = 18.0
_SHUTDOWN_CLEANUP_TIMEOUT_SECONDS = 5.0


class SessionRegistry:
    """Lazily creates and caches one :class:`SessionActor` per Session id.

    Reclamation is background-driven: a single scheduler task (see
    :meth:`start_reclaim_scheduler`) wakes opportunistically — not on a fixed
    interval — when some actor is due (idle past ``idle_reclaim_seconds``) to be
    swept. Actors notify it of state transitions (a run ending, a subscriber
    disconnecting) via ``notify_state_change``, so the task recomputes its
    next deadline instead of poll-looping over a live-growing actor map.
    """

    def __init__(
        self,
        runtime_factory: Callable[[str], SdkRuntimePort],
        options_factory: Callable[[str], Any] | None = None,
        completion_callback: CompletionCallback | None = None,
        idle_reclaim_seconds: float = 300.0,
        stuck_reclaim_seconds: float = 600.0,
        app_event_bus: AppEventBus | None = None,
        app_id: str | None = None,
        runtime_role: AppRuntimeRole | None = None,
        app_event_reporter: AppEventReporter | None = None,
        trigger_instruction_store: TriggerInstructionStore | None = None,
    ) -> None:
        self._runtime_factory = runtime_factory
        self._options_factory = options_factory or (lambda _session_id: None)
        # Trigger runs write the standing prompt here before the actor opens.
        # The options factory reads the same files on every open. A live CLI
        # keeps the prompt from the open that created it.
        self._trigger_instruction_store = trigger_instruction_store
        self._completion_callback = completion_callback
        self._idle_reclaim_seconds = idle_reclaim_seconds
        self._stuck_reclaim_seconds = stuck_reclaim_seconds
        self._app_events: AppEventBus = app_event_bus if app_event_bus is not None else InProcessAppEventBus()
        self._app_id = app_id
        self._runtime_role = runtime_role
        self._app_event_reporter = app_event_reporter
        # The emitter is attached only when the app scope is known; otherwise the
        # actor degrades to no-op publishing (tests construct bare registries).
        self._app_event_emitter: AppEventEmitter | None = (
            self._emit_app_event if app_id is not None and runtime_role is not None else None
        )
        self._actors: dict[str, SessionActor] = {}
        # One-shot controls captured only during forced replacement. Graceful
        # config rebuilds must instead use their newly supplied launch options.
        self._runtime_controls: dict[str, tuple[Any, Any]] = {}
        self._lock = asyncio.Lock()
        self._reclaim_event = asyncio.Event()
        self._reclaim_task: asyncio.Task[None] | None = None
        # Detached T2 retry tasks (spawned by ``_emit_app_event`` after a failed
        # first attempt) are tracked so ``close_all`` can drain them on teardown.
        self._retry_report_tasks: set[asyncio.Task[None]] = set()
        # Detached SDK/app-event/completion cleanup remains owned here until
        # completion, including Runner shutdown.
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._closing_all = False

    def note_trigger_instruction(self, session_id: str, instruction: str | None) -> None:
        """Persist the standing trigger prompt for the next CLI open of this session.

        ``None`` leaves the file unchanged, so a chat run neither writes nor
        clears it. A blank string deletes it. The write happens before
        ``get_or_create``; an already-open CLI is unchanged until the next open.
        """
        store = self._trigger_instruction_store
        if instruction is None or store is None:
            return
        store.write(session_id, instruction)

    def _unlink_session_files(self, session_id: str) -> None:
        self._runtime_controls.pop(session_id, None)
        unlink_transcripts(session_id)
        store = self._trigger_instruction_store
        if store is not None:
            store.discard(session_id)

    @property
    def app_events(self) -> AppEventBus:
        """The app-scoped, bounded runtime event bus (ADR D6).

        Held by the registry so the Runner HTTP surface reaches it through
        ``_REGISTRY_KEY``; producers (阶段 B) emit via the actor's injected
        emitter, never by touching this property directly.
        """
        return self._app_events

    async def _emit_app_event(self, session_id: str, tenant_id: str | None, *, is_end: bool) -> None:
        """Stamp the app scope and publish one run-state flip (D7 ordered pair).

        Start (``is_end=False``) is T1-only: it invalidates the catalog view
        immediately and has no outbound effect. End (``is_end=True``) first
        attempts T2 (Runner→Node ``mark_unread_after_run``) synchronously, then
        always fans out T1 — a best-effort view invalidation must never be
        blocked by the outbound hop. A failed first T2 attempt hands the
        remaining bounded retries to a background task so the run-settle path
        stays fast.
        """
        assert self._app_id is not None
        assert self._runtime_role is not None
        event = AppRuntimeEvent(
            type="session_run_state_changed",
            app_id=self._app_id,
            tenant_id=tenant_id,
            role=self._runtime_role,
            session_id=session_id,
            seq=self._app_events.next_seq(),
        )
        if is_end and self._app_event_reporter is not None:
            delivered = False
            try:
                delivered = await self._app_event_reporter.report(event, attempts=1)
            except Exception:
                logger.exception("app event T2 first attempt failed sid=%s", session_id)
            if not delivered:
                logger.warning("app event T2 first attempt failed sid=%s; retrying in background", session_id)
                task = asyncio.create_task(self._retry_report(event))
                self._retry_report_tasks.add(task)
                task.add_done_callback(self._retry_report_tasks.discard)
        self._app_events.emit(event)

    async def _retry_report(self, event: AppRuntimeEvent) -> None:
        """Background T2 retry after a failed first attempt (bounded, idempotent)."""
        if self._app_event_reporter is None:
            return
        try:
            delivered = await self._app_event_reporter.report(event)
            if not delivered:
                logger.error("app event T2 retry exhausted sid=%s", event.session_id)
        except Exception:
            logger.exception("app event T2 retry raised sid=%s", event.session_id)

    def _options_for_open(self, session_id: str) -> Any:
        options = self._options_factory(session_id)
        controls = self._runtime_controls.get(session_id)
        if controls is None or options is None:
            return options
        permission_mode, model = controls
        # A shallow copy preserves adapter-private handles carried on SDK options;
        # dataclasses.replace would silently discard them before open() reads them.
        copied = copy.copy(options)
        copied.permission_mode = permission_mode
        copied.model = model
        return copied

    async def get_or_create(self, session_id: str) -> SessionActor:
        """Return the live actor for ``session_id``, rebuilding a closed one.

        A closed-but-still-registered actor (e.g. an ephemeral one whose
        self-recycle is racing the next run for the same Session) is
        transparently replaced once its SDK disconnect finished. While a
        disconnect retry is pending the closed actor stays in the map so the
        reclaim sweep can retry it — callers handed that actor surface
        ``RuntimeControlError`` (409 at the HTTP surface) instead.
        """
        async with self._lock:
            if self._closing_all:
                raise RuntimeControlError("runtime registry is shutting down")
            actor = self._actors.get(session_id)
            if actor is not None and (not actor.is_closed or not actor.is_disconnected):
                return actor
            # The old actor is already replaceable. Capture its controls while
            # holding the same registry lock used by close(); otherwise a late
            # identity-guarded callback could skip saving and this rebuild would
            # silently revert plan/model to launch defaults.
            if actor is not None and actor.preserve_runtime_controls:
                self._runtime_controls[session_id] = actor.runtime_controls
            actor = SessionActor(
                session_id=session_id,
                runtime=self._runtime_factory(session_id),
                options=self._options_for_open(session_id),
                completion_callback=self._completion_callback,
                close_callback=self.close,
                cleanup_callback=self._track_background_task,
                state_change_callback=self.notify_state_change,
                app_event_emitter=self._app_event_emitter,
            )
            await actor.start()
            self._actors[session_id] = actor
            self._runtime_controls.pop(session_id, None)
            self.notify_state_change()
            return actor

    def get(self, session_id: str) -> SessionActor | None:
        """Return the actor if present, without creating one."""
        return self._actors.get(session_id)

    async def close(self, session_id: str, actor: SessionActor | None = None) -> None:
        """Close and drop one Session's actor (idle release / explicit close).

        The actor entry is only removed once its SDK subprocess is actually
        freed. A transient ``disconnect()`` failure leaves the actor in the map
        (its teardown already ran) so a later :meth:`reap_idle` sweep retries the
        disconnect rather than orphaning the CLI process.

        When ``actor`` is given (the self-recycle callback), the close is
        skipped if the registry entry has since been rebuilt to a different
        actor — tearing down the replacement would kill its live CLI session.
        The pop is likewise guarded so a late recycle never drops the rebuilt
        entry.
        """
        async with self._lock:
            registered = self._actors.get(session_id)
        if registered is None:
            return
        if actor is not None and registered is not actor:
            logger.info("registry close skipped: sid=%s entry rebuilt", session_id)
            return
        if registered.preserve_runtime_controls:
            self._runtime_controls[session_id] = registered.runtime_controls
        await registered.close()
        if registered.is_disconnected:
            async with self._lock:
                if self._actors.get(session_id) is registered:
                    self._actors.pop(session_id, None)

    def _track_background_task(self, task: asyncio.Task[None]) -> None:
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def close_all(self) -> None:
        """Stop producers, close actors, and drain late-registering cleanup tasks."""
        async with self._lock:
            self._closing_all = True
            actors = list(self._actors.values())
            self._actors.clear()
            self._runtime_controls.clear()
        close_results = await asyncio.gather(
            *(actor.close(force=True) for actor in actors),
            return_exceptions=True,
        )
        for actor, result in zip(actors, close_results, strict=True):
            if isinstance(result, BaseException):
                logger.error(
                    "actor shutdown failed sid=%s",
                    actor._session_id,
                    exc_info=(type(result), result, result.__traceback__),
                )
        # Forced aborts and failed app-event attempts can register another task
        # while this batch is draining. Repeat until both producer-owned sets are
        # stably empty, but never let a broken SDK cleanup pin container shutdown.
        deadline = asyncio.get_running_loop().time() + _SHUTDOWN_CLEANUP_TIMEOUT_SECONDS
        while True:
            pending = set(self._background_tasks) | set(self._retry_report_tasks)
            if not pending:
                return
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                pending.update(self._background_tasks)
                pending.update(self._retry_report_tasks)
                for task in pending:
                    task.cancel()
                logger.warning("runner shutdown cancelled %d stuck cleanup tasks", len(pending))
                return
            done, _still_pending = await asyncio.wait(pending, timeout=remaining)
            for task in done:
                self._background_tasks.discard(task)
                self._retry_report_tasks.discard(task)
                if not task.cancelled():
                    task.exception()
            await asyncio.sleep(0)

    def notify_state_change(self) -> None:
        """Wake the reclaim scheduler so it recomputes the nearest deadline.

        Called by actors when their reclamation eligibility changes (a run
        settles, a subscriber disconnects, a session is created/dropped). It is
        a cheap ``Event.set`` — the scheduler task decides what (if anything)
        is actually due. Safe to call from any task; no locking (the scheduler
        re-reads the actor map on each wake).
        """
        self._reclaim_event.set()

    def start_reclaim_scheduler(self) -> None:
        """Launch the background reclaim task once (idempotent)."""
        if self._reclaim_task is not None and not self._reclaim_task.done():
            return
        self._reclaim_task = asyncio.create_task(self._reclaim_scheduler_loop())

    async def stop_reclaim_scheduler(self) -> None:
        """Cancel the reclaim task (node shutdown); no-op if never started."""
        task = self._reclaim_task
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        self._reclaim_task = None

    async def _reclaim_scheduler_loop(self) -> None:
        """Semi-lazy reclaim loop: sleep until the nearest eligible deadline.

        There is no fixed heart-beat. Each iteration computes the earliest
        moment at least one actor becomes drain-eligible (settled, no live
        subscriber, idle long enough) and waits until then — or until a state
        transition calls :meth:`notify_state_change` and wakes it early to
        recompute. Idle maps therefore cost nothing until an actor is actually
        due, and a burst of transitions coalesces into a single re-scan rather
        than a per-second poll.
        """
        while True:
            try:
                deadline = self._next_reclaim_deadline()
                if deadline is None:
                    # Nothing is due and nothing is drain-eligible: park until a
                    # state change signals a new candidate.
                    self._reclaim_event.clear()
                    await self._reclaim_event.wait()
                    continue
                timeout = max(0.0, deadline - time.monotonic())
                self._reclaim_event.clear()
                try:
                    await asyncio.wait_for(self._reclaim_event.wait(), timeout=timeout)
                except TimeoutError:
                    # Deadline elapsed without an intervening state change: sweep.
                    await self.reap_idle()
            except asyncio.CancelledError:
                raise
            except Exception:
                # A single bad sweep must never kill the scheduler.
                logger.exception("reclaim scheduler iteration failed")

    def _next_reclaim_deadline(self) -> float | None:
        """Earliest ``monotonic`` instant an actor becomes drain-eligible.

        Only idle-eligible actors (settled, no active run/service run, no
        subscriber) set a deadline — ``idle_seconds`` counts down to
        ``idle_reclaim_seconds``. Stuck in-flight runs also bound the sweep via
        ``stuck_reclaim_seconds`` so the task wakes to force-close them.
        Returns ``None`` when no actor has a bounded deadline (nothing worth
        scheduling absent a later state change).
        """
        earliest: float | None = None
        now = time.monotonic()
        for actor in self._actors.values():
            if actor.has_active_run:
                threshold = self._stuck_reclaim_seconds
            elif actor.has_active_service_run or actor.subscriber_count > 0:
                continue
            else:
                threshold = self._idle_reclaim_seconds
            remaining = threshold - actor.idle_seconds
            due_at = now + max(0.0, remaining)
            if earliest is None or due_at < earliest:
                earliest = due_at
        return earliest

    async def drain_all(self, timeout: float) -> int:
        """Gracefully drain every live actor's in-flight run; keep the actors.

        Called before a config-save container rebuild tears this app's container
        down: each active run is interrupted and awaited to its ``agent_stopped``
        terminal so the front-end sees a neutral stop over its live events stream
        instead of a hard-cut. Runs concurrently, so the whole sweep is bounded by
        ``timeout`` regardless of session count. Best-effort — a timed-out actor
        is simply not counted; teardown proceeds either way. Actors are NOT
        closed: the ``agent_stopped`` frames still have to fan out to subscribers.
        Returns the number of actors that reached idle within ``timeout``.
        """
        actors = list(self._actors.values())
        if not actors:
            return 0
        results = await asyncio.gather(*(actor.drain(timeout) for actor in actors), return_exceptions=True)
        return sum(1 for result in results if result is True)

    def idle_sessions(self, threshold_seconds: float) -> list[str]:
        """Session ids idle at least ``threshold_seconds`` (5-min disconnect sweep)."""
        return [sid for sid, actor in self._actors.items() if actor.idle_seconds >= threshold_seconds]

    async def reap_idle(self) -> int:
        """Lazily reclaim settled-and-idle sessions and stuck in-flight ones.

        No background timer: the caller invokes this opportunistically (on a new
        run start and on a run's convergence). One pass over the actor map, two
        cases both read off ``actor.idle_seconds`` (time since the last SDK
        message/activity — a genuinely stuck run is one whose SDK has gone silent,
        not one still streaming). Thresholds come from the registry's own config
        (``idle_reclaim_seconds`` / ``stuck_reclaim_seconds``).

        * Idle reclaim — settled (no in-flight run), no live SSE subscriber, and
          quiet at least the idle threshold (default 5 min).
        * Stuck reclaim — an in-flight run whose SDK has been silent for at least
          the stuck threshold (default 10 min); force-closed so the SDK subprocess
          is freed.

        Returns the number of sessions closed. ``close`` is idempotent (``_closed``).
        """
        victims: list[str] = []
        logger.info(
            "reap scan: actors=%d idle_threshold=%.0fs stuck_threshold=%.0fs",
            len(self._actors),
            self._idle_reclaim_seconds,
            self._stuck_reclaim_seconds,
        )
        for sid, actor in self._actors.items():
            idle = actor.idle_seconds
            active_run = actor.has_active_run
            service_run = actor.has_active_service_run
            subscribers = actor.subscriber_count
            if actor.has_active_run:
                reason = "stuck" if idle >= self._stuck_reclaim_seconds else "running"
                if idle >= self._stuck_reclaim_seconds:
                    victims.append(sid)
                logger.info(
                    "reap scan sid=%s idle=%.1fs active_run=%s -> %s",
                    sid,
                    idle,
                    active_run,
                    reason,
                )
                continue
            if actor.has_active_service_run or actor.subscriber_count > 0:
                logger.info(
                    "reap scan sid=%s idle=%.1fs active_run=%s service_run=%s subscribers=%d -> keep",
                    sid,
                    idle,
                    active_run,
                    service_run,
                    subscribers,
                )
                continue
            if actor.idle_seconds >= self._idle_reclaim_seconds:
                victims.append(sid)
                logger.info(
                    "reap scan sid=%s idle=%.1fs -> VICTIM (settled+idle)",
                    sid,
                    idle,
                )
            else:
                logger.info(
                    "reap scan sid=%s idle=%.1fs -> keep (below idle threshold)",
                    sid,
                    idle,
                )
        for sid in victims:
            logger.info("reap close sid=%s", sid)
            await self.close(sid)
        if victims:
            logger.info("reap closed %d session(s): %s", len(victims), victims)
        else:
            logger.info("reap: no victims this pass")
        return len(victims)

    async def _delete_transcript_if_idle(self, session_id: str) -> str:
        """Delete one session's transcript unless a live actor is busy.

        Returns ``"deleted"`` or ``"busy"``. The busy re-check and close are
        serialized with the actor's run-start lock (see
        :meth:`SessionActor.close_if_idle`) so a run that is just about to begin
        cannot slip past the check; a concurrent rebuild (a new actor for the
        same id) is likewise treated as busy rather than unlinking a live
        transcript. An ``OSError`` from the unlink propagates so the HTTP surface
        maps it to ``session_delete_failed``.
        """
        async with self._lock:
            actor = self._actors.get(session_id)
        if actor is None:
            await asyncio.to_thread(self._unlink_session_files, session_id)
            return "deleted"
        if not await actor.close_if_idle():
            return "busy"
        async with self._lock:
            if self._actors.get(session_id) is not actor:
                # A concurrent get_or_create rebuilt the entry: the session is
                # live again — do not unlink its transcript.
                return "busy"
            self._actors.pop(session_id, None)
        await asyncio.to_thread(self._unlink_session_files, session_id)
        return "deleted"

    async def delete(self, session_id: str) -> str:
        """Delete one session's transcript, busy-checked by its live actor.

        Returns ``"deleted"`` or ``"busy"``. A busy session has a live actor with
        an in-flight/queued run; its Catalog stays archived and the caller retries.
        An idle actor is closed first (frees the SDK CLI subprocess) before the
        transcript is unlinked. An ``OSError`` from the unlink propagates so the
        HTTP surface maps it to ``session_delete_failed``.
        """
        return await self._delete_transcript_if_idle(session_id)

    async def delete_many(self, session_ids: list[str]) -> dict[str, list[str]]:
        """Batch-delete transcripts; busy sessions skipped, unlink failures logged.

        Applies the single-delete busy/idempotency rules per id and returns
        ``{"deleted": [...], "busy": [...]}`` in input order. An id whose unlink
        raised, whose close exceeded the per-session cap, or that was not started
        before the batch budget elapsed is in neither list (left for the next
        retry, where a missing file counts as success), so the Catalog is never
        told to drop a row whose transcript delete did not confirm.
        """
        semaphore = asyncio.Semaphore(_DELETE_MANY_CONCURRENCY)
        deadline = time.monotonic() + _DELETE_MANY_BUDGET_SECONDS

        async def _one(sid: str) -> str | None:
            async with semaphore:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.info("transcript delete skipped sid=%s; batch budget elapsed", sid)
                    return None
                try:
                    return await asyncio.wait_for(
                        self._delete_transcript_if_idle(sid),
                        timeout=min(_DELETE_MANY_SESSION_TIMEOUT_SECONDS, remaining),
                    )
                except TimeoutError:
                    logger.warning("transcript delete timed out sid=%s; skipped for retry", sid)
                    return None
                except OSError:
                    logger.exception("transcript unlink failed sid=%s; skipped for retry", sid)
                    return None

        verdicts = await asyncio.gather(*(_one(sid) for sid in session_ids))
        deleted = [sid for sid, verdict in zip(session_ids, verdicts) if verdict == "deleted"]
        busy = [sid for sid, verdict in zip(session_ids, verdicts) if verdict == "busy"]
        return {"deleted": deleted, "busy": busy}

    def run_statuses(self, session_ids: list[str]) -> dict[str, str]:
        """Best-effort ``running``/``idle`` projection per session id.

        Read-only display marker sourced from each live actor's
        ``has_active_run`` predicate; an id with no live actor is idle. Never
        persisted and never used in any business decision.
        """
        return {
            sid: ("running" if (actor := self._actors.get(sid)) is not None and actor.has_active_run else "idle")
            for sid in session_ids
        }

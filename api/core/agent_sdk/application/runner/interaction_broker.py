"""InteractionBroker — the SessionActor's pending-HITL-request registry.

A HITL request (决策 3/8) arises when the SDK ``can_use_tool`` callback needs a
user decision. The adapter calls the SessionActor's :class:`PermissionHandler`
with a neutral :class:`InteractionRequest`; the actor mints a platform
``request_id``, opens a future here, projects an ``interaction_required`` event,
and awaits the future. The answer (a ``ResolveInteractionCommand`` off the
control plane) resolves it out of band — NOT through the normal message queue,
which would deadlock the run that is blocking inside the callback.

``can_use_tool`` may run concurrently (the SDK tracks one waiter per
``tool_use_id``) and may be cancelled (control_cancel_request / disconnect), so
every request is an independent future keyed by ``request_id`` and correlated to
its ``tool_use_id`` and ``run_id``. Every terminal path — answer, timeout, Stop,
close, runtime loss, SDK cancellation — must settle the future exactly once, or
the run stays wedged (决策 8).
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass

from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest


class InteractionError(Exception):
    """Base for broker faults surfaced to the control plane as domain errors."""


class InteractionNotFoundError(InteractionError):
    """No pending interaction for this request_id (never existed)."""


class InteractionAlreadyResolvedError(InteractionError):
    """The interaction was already answered (idempotent: first answer wins)."""


class ApprovalAuthorityTransferredError(InteractionError):
    """The answerer is not the current takeover holder (审批权已转移)."""


@dataclass
class PendingInteraction:
    """One in-flight HITL request awaiting a decision."""

    request_id: str
    tool_use_id: str
    run_id: str | None
    request: InteractionRequest
    config_fingerprint: str | None
    future: asyncio.Future[InteractionDecision]
    resolved: bool = False


@dataclass
class RegisteredInteraction:
    """Return of :meth:`register`: the pending record plus its awaitable."""

    request_id: str
    pending: PendingInteraction


class InteractionBroker:
    """Owns the pending HITL futures for one Session (single-actor, single loop).

    Not thread-safe by design: it lives inside one SessionActor's event loop and
    is only ever touched from that loop's coroutines, so no lock is needed.
    """

    def __init__(self) -> None:
        self._pending: dict[str, PendingInteraction] = {}
        # request_ids already settled (answered or cancelled). Kept so a late or
        # duplicate answer is distinguishable (already_resolved) from one that
        # never existed (not_found), rather than both collapsing to not_found.
        self._settled: set[str] = set()

    def register(
        self,
        request: InteractionRequest,
        *,
        run_id: str | None,
        config_fingerprint: str | None = None,
    ) -> RegisteredInteraction:
        """Open a future for a new interaction and return its record.

        The caller (SessionActor) projects an ``interaction_required`` event from
        the returned record, then awaits ``pending.future``. ``request_id`` is a
        fresh platform id; the SDK ``tool_use_id`` is kept for correlation.
        """
        request_id = uuid.uuid4().hex
        loop = asyncio.get_event_loop()
        pending = PendingInteraction(
            request_id=request_id,
            tool_use_id=request.tool_use_id,
            run_id=run_id,
            request=request,
            config_fingerprint=config_fingerprint,
            future=loop.create_future(),
        )
        self._pending[request_id] = pending
        return RegisteredInteraction(request_id=request_id, pending=pending)

    def resolve(
        self, request_id: str, decision: InteractionDecision, *, run_id: str | None = None
    ) -> PendingInteraction:
        """Settle a pending interaction with the user's decision (idempotent-guarded).

        Raises :class:`InteractionNotFoundError` for an unknown id and
        :class:`InteractionAlreadyResolvedError` for a second answer, so the control
        plane can map them to stable domain errors. Pops the record so the
        request_id cannot be answered twice.
        """
        pending = self._pending.get(request_id)
        if pending is not None and run_id is not None and pending.run_id != run_id:
            raise InteractionNotFoundError(request_id)
        if pending is None:
            if request_id in self._settled:
                raise InteractionAlreadyResolvedError(request_id)
            raise InteractionNotFoundError(request_id)
        pending.resolved = True
        self._pending.pop(request_id, None)
        self._settled.add(request_id)
        if not pending.future.done():
            pending.future.set_result(decision)
        return pending

    def cancel(self, request_id: str, *, reason: str = "cancelled") -> PendingInteraction | None:
        """Cancel one pending interaction (deny with interrupt), if still open.

        Used when a specific request must be abandoned (its run Stopped). Settles
        the future with a deny so the awaiting callback returns a
        ``PermissionResultDeny`` rather than hanging. Returns the record (for the
        caller to emit an ``interaction_resolved``), or None if already gone.
        """
        pending = self._pending.pop(request_id, None)
        if pending is None or pending.resolved:
            return None
        pending.resolved = True
        self._settled.add(request_id)
        if not pending.future.done():
            pending.future.set_result(InteractionDecision(behavior="deny", message=reason, interrupt=True))
        return pending

    def cancel_run(self, run_id: str | None, *, reason: str = "cancelled") -> list[PendingInteraction]:
        """Cancel every pending interaction belonging to one run (Stop path)."""
        victims = [p for p in self._pending.values() if p.run_id == run_id]
        return [c for p in victims if (c := self.cancel(p.request_id, reason=reason)) is not None]

    def cancel_all(self, *, reason: str = "runtime_lost") -> list[PendingInteraction]:
        """Cancel every pending interaction (close / disconnect / runtime loss)."""
        request_ids = list(self._pending.keys())
        return [c for rid in request_ids if (c := self.cancel(rid, reason=reason)) is not None]

    def get(self, request_id: str) -> PendingInteraction | None:
        return self._pending.get(request_id)

    def pending(self) -> list[PendingInteraction]:
        """Open interactions in arrival order, for a reconnecting subscriber."""
        return list(self._pending.values())

    def has_pending(self, run_id: str | None = None) -> bool:
        """Whether any interaction is pending (optionally for a specific run)."""
        if run_id is None:
            return bool(self._pending)
        return any(p.run_id == run_id for p in self._pending.values())

    @property
    def pending_count(self) -> int:
        return len(self._pending)

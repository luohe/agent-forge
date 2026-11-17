"""AppEventBus — the app-scoped, bounded runtime event channel (ADR D6).

This module is the *transport* half of the AppEventBus abstraction. It carries
pure invalidation notifications — "something changed behind you, go re-derive
your view" — and nothing else. It is deliberately agnostic to what an event
means: no business semantics, no state values, no persistence, no per-session
content. The only producer in v1 is the ``has_active_run`` flip (阶段 B); the
first consumer is the session-catalog re-fetch (阶段 C/E).

QoS boundary (ADR D6): unlike ``SessionActor._emit``'s unbounded, lossless
``put``, the producers here run on the run-settle path, so a stalled subscriber
must never block a run finishing, reclamation, or ephemeral recycle. Each
subscriber therefore gets a bounded queue with drop-oldest: when full, the
oldest invalidation is discarded in favour of the newest — a fresh "run ended"
is strictly more actionable than a stale "run started".
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

AppRuntimeEventType = Literal["session_run_state_changed"]
AppRuntimeRole = Literal["preview", "published"]

#: Default per-subscriber queue bound. Bounded so emit never blocks (F-8); the
#: value is intentionally small — an invalidation is only ever a "please refresh"
#: nudge, so anything older than the last handful is worthless.
DEFAULT_QUEUE_MAXSIZE = 128


class AppRuntimeEvent(BaseModel):
    """Envelope v1 (contract §3 / PRD §4.2).

    Pure invalidation: there is deliberately **no ``state`` field** (D3) — the
    single source of truth for ``run_status``/``unread`` stays the catalog
    overlay, and consumers must re-derive it rather than read a value out of
    this event. ``seq`` is monotonic only within the current Runner process
    generation; cross-reconnect dedup keys off ``(session_id, type, ts)``, never
    ``seq`` (D6).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    v: Literal[1] = 1
    type: AppRuntimeEventType
    app_id: str
    tenant_id: str | None = None
    role: AppRuntimeRole
    session_id: str | None = None
    seq: int
    ts: str = Field(default_factory=lambda: datetime.now(UTC).isoformat().replace("+00:00", "Z"))


class AppEventBus(Protocol):
    """Port for the app-scoped event channel (ADR D6).

    ``emit`` is synchronous and non-blocking; producers call it from run-settle
    paths. ``subscribe`` hands back a per-subscriber queue the HTTP surface
    (阶段 C) drains; ``unsubscribe`` is the matching cleanup on client
    disconnect. ``next_seq`` stamps the per-process monotonic ``seq``.
    """

    def emit(self, event: AppRuntimeEvent) -> None: ...

    def subscribe(self) -> asyncio.Queue[AppRuntimeEvent]: ...

    def unsubscribe(self, queue: asyncio.Queue[AppRuntimeEvent]) -> None: ...

    def next_seq(self) -> int: ...


class AppEventEmitter(Protocol):
    """Publisher the actor holds instead of the bus/reporter (transport decoupled).

    The actor supplies only what it knows — its own ``session_id``, the run's
    ``tenant_id``, and whether this is a start (``is_end=False``, T1 only) or an
    end (``is_end=True``, T2-then-T1 ordered pair). The registry's closure stamps
    the app-scoped ``app_id``/``role``/``seq`` it owns and publishes.
    """

    async def __call__(self, session_id: str, tenant_id: str | None, *, is_end: bool) -> None: ...


class AppEventReporter(Protocol):
    """T2 outbound (Runner→Node). ``report`` returns True iff delivered.

    A 4xx (including a stale-instance 409) is a definitive failure — no retry,
    return False immediately. Only 5xx / timeout / connection errors retry, up
    to ``attempts`` (default the reporter's configured bound).
    """

    async def report(self, event: AppRuntimeEvent, *, attempts: int | None = None) -> bool: ...


class InProcessAppEventBus:
    """Process-internal fan-out over bounded per-subscriber queues.

    ``emit`` iterates the subscriber set and ``put_nowait``s the event into each
    queue; a full queue drops its oldest item first. Nothing here awaits, so a
    stalled subscriber costs at most one dropped item and a warning log line per
    emit — never a blocked producer.
    """

    def __init__(self, maxsize: int = DEFAULT_QUEUE_MAXSIZE) -> None:
        self._maxsize = maxsize
        self._subscribers: set[asyncio.Queue[AppRuntimeEvent]] = set()
        self._seq = 0
        self._dropped = 0

    @property
    def maxsize(self) -> int:
        return self._maxsize

    @property
    def dropped_count(self) -> int:
        """Cumulative number of invalidation events dropped for full queues."""
        return self._dropped

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def emit(self, event: AppRuntimeEvent) -> None:
        for queue in tuple(self._subscribers):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self._drop_oldest(queue)
                queue.put_nowait(event)

    def subscribe(self) -> asyncio.Queue[AppRuntimeEvent]:
        queue: asyncio.Queue[AppRuntimeEvent] = asyncio.Queue(maxsize=self._maxsize)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[AppRuntimeEvent]) -> None:
        self._subscribers.discard(queue)

    def next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _drop_oldest(self, queue: asyncio.Queue[AppRuntimeEvent]) -> None:
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        self._dropped += 1
        logger.warning(
            "app event dropped for stalled subscriber; total_dropped=%d",
            self._dropped,
        )

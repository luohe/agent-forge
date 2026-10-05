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
from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.runner.sdk_runtime_port import SdkRuntimePort
from core.agent_sdk.application.runner.session_actor import CompletionCallback, SessionActor


class SessionRegistry:
    """Lazily creates and caches one :class:`SessionActor` per Session id."""

    def __init__(
        self,
        runtime_factory: Callable[[str], SdkRuntimePort],
        options_factory: Callable[[str], Any] | None = None,
        completion_callback: CompletionCallback | None = None,
        idle_reclaim_seconds: float = 300.0,
        stuck_reclaim_seconds: float = 600.0,
    ) -> None:
        self._runtime_factory = runtime_factory
        self._options_factory = options_factory or (lambda _session_id: None)
        self._completion_callback = completion_callback
        self._idle_reclaim_seconds = idle_reclaim_seconds
        self._stuck_reclaim_seconds = stuck_reclaim_seconds
        self._actors: dict[str, SessionActor] = {}
        self._lock = asyncio.Lock()

    async def get_or_create(self, session_id: str) -> SessionActor:
        """Return the existing actor for ``session_id`` or start a new one."""
        async with self._lock:
            actor = self._actors.get(session_id)
            if actor is not None:
                return actor
            actor = SessionActor(
                session_id=session_id,
                runtime=self._runtime_factory(session_id),
                options=self._options_factory(session_id),
                completion_callback=self._completion_callback,
                close_callback=self.close,
            )
            await actor.start()
            self._actors[session_id] = actor
            return actor

    def get(self, session_id: str) -> SessionActor | None:
        """Return the actor if present, without creating one."""
        return self._actors.get(session_id)

    async def close(self, session_id: str) -> None:
        """Close and drop one Session's actor (idle release / explicit close)."""
        async with self._lock:
            actor = self._actors.pop(session_id, None)
        if actor is not None:
            await actor.close()

    async def close_all(self) -> None:
        """Close every actor (node shutdown)."""
        async with self._lock:
            actors = list(self._actors.values())
            self._actors.clear()
        for actor in actors:
            await actor.close()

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
        results = await asyncio.gather(
            *(actor.drain(timeout) for actor in actors), return_exceptions=True
        )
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
        for sid, actor in self._actors.items():
            if actor.has_active_run:
                if actor.idle_seconds >= self._stuck_reclaim_seconds:
                    victims.append(sid)
                continue
            if actor.has_active_service_run or actor.subscriber_count > 0:
                continue
            if actor.idle_seconds >= self._idle_reclaim_seconds:
                victims.append(sid)
        for sid in victims:
            await self.close(sid)
        return len(victims)

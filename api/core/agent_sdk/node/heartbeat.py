"""Heartbeat — node registration + periodic Redis liveness reporting (Task 8, G-2/G-4).

On startup the Node Agent registers its ``node_id``/``internal_url`` in the PG
``nodes`` table (durable identity) via the injected ``registrar``, then beats on a
~10s period into Redis (volatile heartbeat + resource water-mark) via the Task 3
``RedisRuntimeState``. The 10s period against the 30s heartbeat TTL gives the
"three misses ≈ 30s → offline" liveness rule (ADR-5).

Both startup registration and the beat loop tolerate transient outages so a
control-plane/Redis restart window does not leave the node stuck offline:
registration retries with capped backoff in the background, and a failed beat
(Redis connection error) is retried on the next period instead of killing the loop.

Backend-neutral: the Redis state and the ``nodes``-table registrar are injected;
resource sampling is a plain callable so tests stay deterministic (no psutil, no
real disk). No ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from redis.exceptions import RedisError

from core.agent_sdk.adapters.redis_runtime_state import NodeResource

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NodeIdentity:
    """This node's deployment-fixed identity (G-2)."""

    node_id: str
    internal_url: str


class _RedisStateLike(Protocol):
    async def record_node_heartbeat(self, node_id: str, resource: NodeResource) -> None: ...


class _NodeRegistrar(Protocol):
    """Writes node identity to the PG ``nodes`` table (Task 9 supplies the impl)."""

    async def register(self, node_id: str, internal_url: str) -> None: ...


class Heartbeat:
    """Registers the node (with retry), then periodically reports heartbeat + resources."""

    def __init__(
        self,
        *,
        identity: NodeIdentity,
        redis_state: _RedisStateLike,
        registrar: _NodeRegistrar,
        resource_sampler: Callable[[], dict[str, Any]],
        interval_seconds: int = 10,
        register_retry_initial_seconds: float = 1.0,
        register_retry_max_seconds: float = 30.0,
    ) -> None:
        self._identity = identity
        self._redis_state = redis_state
        self._registrar = registrar
        self._resource_sampler = resource_sampler
        self._interval = interval_seconds
        self._register_retry_initial = register_retry_initial_seconds
        self._register_retry_max = register_retry_max_seconds
        self._task: asyncio.Task[None] | None = None
        self._register_task: asyncio.Task[None] | None = None

    async def register(self) -> None:
        """Register this node's identity in the durable ``nodes`` table (startup)."""
        await self._registrar.register(self._identity.node_id, self._identity.internal_url)

    async def beat_once(self) -> None:
        """Sample resources and write one heartbeat + resource snapshot to Redis."""
        sample = self._resource_sampler()
        resource = NodeResource(
            node_id=self._identity.node_id,
            internal_url=self._identity.internal_url,
            **sample,
        )
        await self._redis_state.record_node_heartbeat(self._identity.node_id, resource)

    async def start(self) -> None:
        """Launch registration (retrying) and the beat loop as background tasks.

        Registration runs in the background rather than blocking startup: if the
        console API is still starting up during a redeploy, the node keeps serving
        and beating, and registers as soon as the control plane is reachable.
        """
        self._register_task = asyncio.create_task(self._register_with_retry())
        self._task = asyncio.create_task(self._beat_loop())

    async def _register_with_retry(self) -> None:
        delay = self._register_retry_initial
        while True:
            try:
                await self.register()
                logger.info("node %s registered with the control plane", self._identity.node_id)
                return
            except Exception:
                logger.warning(
                    "node %s registration failed; retrying in %.1fs",
                    self._identity.node_id,
                    delay,
                    exc_info=True,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self._register_retry_max)

    async def _beat_loop(self) -> None:
        # Survive transient Redis outages: a single failed beat (e.g. Redis restarts
        # while the node keeps running) must not kill the loop, or the heartbeat key
        # is never rebuilt once Redis recovers and the node shows "心跳异常" until its
        # process restarts. Only Redis connection errors are retried; a
        # programming/config error (e.g. a bad resource sample) propagates and stops
        # the loop loudly instead of being retried forever as a fake transient fault.
        while True:
            try:
                await self.beat_once()
            except RedisError:
                logger.warning(
                    "heartbeat beat failed for node %s (Redis); will retry in %ds",
                    self._identity.node_id,
                    self._interval,
                    exc_info=True,
                )
            await asyncio.sleep(self._interval)

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._register_task) if t is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        self._register_task = None

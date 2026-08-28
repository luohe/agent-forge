"""Heartbeat — node registration + periodic Redis liveness reporting (Task 8, G-2/G-4).

On startup the Node Agent registers its ``node_id``/``internal_url`` in the PG
``nodes`` table (durable identity) via the injected ``registrar``, then beats on a
~10s period into Redis (volatile heartbeat + resource water-mark) via the Task 3
``RedisRuntimeState``. The 10s period against the 30s heartbeat TTL gives the
"three misses ≈ 30s → offline" liveness rule (ADR-5).

Backend-neutral: the Redis state and the ``nodes``-table registrar are injected;
resource sampling is a plain callable so tests stay deterministic (no psutil, no
real disk). No ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from core.agent_sdk.adapters.redis_runtime_state import NodeResource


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
    """Registers the node once, then periodically reports heartbeat + resources."""

    def __init__(
        self,
        *,
        identity: NodeIdentity,
        redis_state: _RedisStateLike,
        registrar: _NodeRegistrar,
        resource_sampler: Callable[[], dict[str, Any]],
        interval_seconds: int = 10,
    ) -> None:
        self._identity = identity
        self._redis_state = redis_state
        self._registrar = registrar
        self._resource_sampler = resource_sampler
        self._interval = interval_seconds
        self._task: asyncio.Task[None] | None = None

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
        """Register then launch the periodic beat loop as a background task."""
        await self.register()
        self._task = asyncio.create_task(self._beat_loop())

    async def _beat_loop(self) -> None:
        while True:
            await self.beat_once()
            await asyncio.sleep(self._interval)

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

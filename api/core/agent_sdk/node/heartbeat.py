"""Heartbeat — registration + holder-driven liveness reporting (infra TRD §3).

agent-node-logical-binding: the Heartbeat no longer owns a fixed ``NodeIdentity``.
Its identity is the effective identity of the process-shared
:class:`~core.agent_sdk.node.self_config.NodeSelfConfig` holder — the physical
id while unbound, the logical node id once bound. Three cooperating flows:

1. **Startup registration** (retried with capped backoff in the background):
   sends the bootstrap physical identity and, on success, folds the response's
   self-config into the holder (the startup fast path).
2. **Beat loop** (~10s): writes the TTL-bounded heartbeat + resource snapshot
   under ``holder.effective_node_id``. ``service_state == "offline"`` stops the
   writes (the key ages out on its 30s TTL → control plane sees the node
   offline) without ever touching config-pull.
3. **Config-pull** every ``config_pull_every_ticks`` beats (~30s at the 10s
   cadence): refreshes binding + platform config. Failures are logged only —
   the node keeps serving on its cached snapshot (ADR-2). An identity switch
   deletes the stale keys via ``key_cleaner`` and immediately writes the new
   identity (unless offline), converging in one tick instead of waiting out
   the TTL.

Both startup registration and the beat loop tolerate transient outages so a
control-plane/Redis restart window does not leave the node stuck offline.
Backend-neutral: Redis state / registrar / puller / cleaner are injected;
resource sampling is a plain callable so tests stay deterministic (no psutil,
no real disk). No ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from redis.exceptions import RedisError

from core.agent_sdk.adapters.http_node_config_pull import PulledSelfConfig
from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from core.agent_sdk.node.self_config import SERVICE_STATE_OFFLINE, NodeSelfConfig

logger = logging.getLogger(__name__)


class _RedisStateLike(Protocol):
    async def record_node_heartbeat(self, node_id: str, resource: NodeResource) -> None: ...


class _NodeRegistrar(Protocol):
    """Registers the bootstrap identity; returns the self-config fast path."""

    async def register(self, physical_node_id: str, internal_url: str) -> PulledSelfConfig | None: ...


class _ConfigPuller(Protocol):
    """Pulls the latest self-config; ``None`` = keep the cached snapshot."""

    async def pull(self) -> PulledSelfConfig | None: ...


class Heartbeat:
    """Registers the node (with retry), beats under the effective identity, and
    periodically pulls self-config, converging identity switches immediately."""

    def __init__(
        self,
        *,
        holder: NodeSelfConfig,
        redis_state: _RedisStateLike,
        registrar: _NodeRegistrar,
        resource_sampler: Callable[[], dict[str, Any]],
        config_puller: _ConfigPuller | None = None,
        key_cleaner: Callable[[str], Awaitable[None]] | None = None,
        interval_seconds: int = 10,
        config_pull_every_ticks: int = 3,
        register_retry_initial_seconds: float = 1.0,
        register_retry_max_seconds: float = 30.0,
    ) -> None:
        self._holder = holder
        self._redis_state = redis_state
        self._registrar = registrar
        self._resource_sampler = resource_sampler
        self._config_puller = config_puller
        # Deletes stale heartbeat/resource keys of the previous identity
        # (``agent:node:heartbeat:{old}`` + ``agent:node:resource:{old}``).
        self._key_cleaner = key_cleaner
        self._interval = interval_seconds
        self._config_pull_every_ticks = max(1, config_pull_every_ticks)
        self._register_retry_initial = register_retry_initial_seconds
        self._register_retry_max = register_retry_max_seconds
        self._tick_count = 0
        self._task: asyncio.Task[None] | None = None
        self._register_task: asyncio.Task[None] | None = None

    async def register(self) -> None:
        """Register the bootstrap identity and apply the response's self-config."""
        pulled = await self._registrar.register(self._holder.physical_node_id, self._holder.internal_url)
        if pulled is not None:
            await self._apply_pulled_config(pulled)

    async def beat_once(self) -> None:
        """Sample resources and write one heartbeat + resource snapshot to Redis."""
        node_id = self._holder.effective_node_id
        sample = self._resource_sampler()
        resource = NodeResource(
            node_id=node_id,
            internal_url=self._holder.internal_url,
            **sample,
        )
        await self._redis_state.record_node_heartbeat(node_id, resource)

    async def start(self) -> None:
        """Launch registration (retrying) and the beat/pull loop as background tasks.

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
                logger.info("node %s registered with the control plane", self._holder.physical_node_id)
                return
            except Exception:
                logger.warning(
                    "node %s registration failed; retrying in %.1fs",
                    self._holder.physical_node_id,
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
            self._tick_count += 1
            if self._holder.service_state != SERVICE_STATE_OFFLINE:
                try:
                    await self.beat_once()
                except RedisError:
                    logger.warning(
                        "heartbeat beat failed for node %s (Redis); will retry in %ds",
                        self._holder.effective_node_id,
                        self._interval,
                        exc_info=True,
                    )
            if self._config_puller is not None and self._tick_count % self._config_pull_every_ticks == 0:
                await self._pull_config_once()
            await asyncio.sleep(self._interval)

    async def _pull_config_once(self) -> None:
        """Refresh the holder from the console; never raise (ADR-2: serve on cache)."""
        assert self._config_puller is not None
        try:
            pulled = await self._config_puller.pull()
        except Exception:
            logger.warning(
                "config pull failed for node %s; keeping the last known config",
                self._holder.physical_node_id,
                exc_info=True,
            )
            return
        if pulled is None:
            return
        try:
            await self._apply_pulled_config(pulled)
        except RedisError:
            logger.warning(
                "identity-switch write failed for node %s (Redis); next beat converges",
                self._holder.physical_node_id,
                exc_info=True,
            )

    async def _apply_pulled_config(self, pulled: PulledSelfConfig) -> None:
        """Fold a pull into the holder and converge an identity switch in one tick.

        On switch: delete the previous identity's stale heartbeat/resource keys
        (best-effort; TTL is the fallback), then immediately write the new
        identity — unless the node just went offline, in which case no new key
        is written and the offline state converges by TTL.
        """
        old_node_id = self._holder.effective_node_id
        switched = self._holder.apply_pull(
            bound=pulled.bound,
            logical_node_id=pulled.logical_node_id,
            service_state=pulled.service_state,
            platform_config=pulled.platform_config,
        )
        if not switched:
            return
        logger.info("node identity switched: %s -> %s", old_node_id, self._holder.effective_node_id)
        if self._key_cleaner is not None:
            try:
                await self._key_cleaner(old_node_id)
            except Exception:
                logger.warning("failed to delete stale keys for node %s", old_node_id, exc_info=True)
        if self._holder.service_state != SERVICE_STATE_OFFLINE:
            await self.beat_once()

    async def stop(self) -> None:
        tasks = [t for t in (self._task, self._register_task) if t is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._task = None
        self._register_task = None

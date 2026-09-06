"""ContainerManager — one container per App, concurrency-safe (Task 8, §4).

Wraps the Task 2 ``AppRuntime`` port (Task 7's ``DockerAppRuntime`` in
production) with the "exactly one container per App" guarantee the Node Agent
needs. Concurrent ``ensure`` calls for the same App serialize on a per-app
``asyncio.Lock``; inside the critical section a label-based index re-check
(``docker ps -f label`` in production) reuses an existing container instead of
creating a second one.

Backend-neutral: depends only on the injected runtime port and a container index,
never on ``docker`` directly (that stays in the Task 7 adapter).
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus


class _RuntimeLike(Protocol):
    async def ensure_instance(
        self, app_id: str, node_id: str, data_path: str, runtime_env: dict[str, str] | None = None
    ) -> RuntimeRef: ...
    async def start(self, runtime_id: str) -> None: ...
    async def stop(self, runtime_id: str) -> None: ...
    async def destroy(self, runtime_id: str) -> None: ...
    async def inspect(self, runtime_id: str) -> RuntimeStatus: ...


class _ContainerIndex(Protocol):
    """Label-based lookup of an App's existing container id (``None`` if none)."""

    async def find_by_app(self, app_id: str) -> str | None: ...


class ContainerManager:
    """Serializes container lifecycle per App so exactly one container exists."""

    def __init__(self, *, runtime: _RuntimeLike, index: _ContainerIndex) -> None:
        self._runtime = runtime
        self._index = index
        self._locks: dict[str, asyncio.Lock] = {}
        self._refs: dict[str, RuntimeRef] = {}

    def _lock_for(self, app_id: str) -> asyncio.Lock:
        lock = self._locks.get(app_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[app_id] = lock
        return lock

    async def ensure(
        self, app_id: str, node_id: str, data_path: str, runtime_env: dict[str, str] | None = None
    ) -> RuntimeRef:
        """Ensure exactly one container for ``app_id`` (cold-start rebuild).

        Under concurrency, callers serialize on the per-app lock; the first
        creates, the rest observe the cached/label-found ref and reuse it.

        ``runtime_env`` (per-agent resolved config: model / credentials / declared
        vars) is applied only when a container is actually created here. A reused
        container keeps the env it was built with — config changes take effect on
        the next rebuild (决策: session 不固定快照, 但容器 env 随重建刷新), which is
        why an edit must re-ensure (destroy + ensure) to pick up new config.
        """
        async with self._lock_for(app_id):
            cached = self._refs.get(app_id)
            if cached is not None:
                # Validate the cached ref against the label index: the container
                # may have been removed out-of-band (docker rm, host prune, a
                # crash-driven reap) since we cached it. A stale ref would make
                # every downstream inspect/proxy call fail with NotFound and never
                # self-heal, so drop it and fall through to rebuild when the
                # labelled container is gone.
                if await self._index.find_by_app(app_id) == cached.runtime_id:
                    return cached
                self._refs.pop(app_id, None)

            # Label re-check inside the critical section: a container may already
            # exist from a previous Node Agent run (survives restart).
            existing_id = await self._index.find_by_app(app_id)
            if existing_id is not None:
                ref = RuntimeRef(runtime_backend="docker", runtime_id=existing_id)
                self._refs[app_id] = ref
                return ref

            ref = await self._runtime.ensure_instance(app_id, node_id, data_path, runtime_env=runtime_env)
            self._refs[app_id] = ref
            return ref

    async def stop(self, app_id: str) -> None:
        async with self._lock_for(app_id):
            ref = self._refs.get(app_id)
            if ref is not None:
                await self._runtime.stop(ref.runtime_id)

    async def destroy(self, app_id: str) -> None:
        async with self._lock_for(app_id):
            ref = self._refs.pop(app_id, None)
            if ref is None:
                return
            # Validate against the label index before tearing down: the container
            # may have been removed out-of-band (docker rm / prune / a crash reap)
            # since we cached the ref. Destroying a runtime id that no longer
            # exists raises NotFound in the docker adapter, which turns a config-save
            # recreate into a 500 and aborts the credentialed rebuild that follows.
            # A ref the index no longer knows is already gone — dropping it (done
            # above) is the whole job.
            if await self._index.find_by_app(app_id) != ref.runtime_id:
                return
            await self._runtime.destroy(ref.runtime_id)

    async def self_check(self, app_id: str) -> RuntimeStatus | None:
        """Return the App container's runtime status, or ``None`` if unknown/gone.

        Validates the cached ref against the label index before inspecting: a ref
        whose container was removed out-of-band (docker rm mid-session, the node
        process still running so the ref lingers) would otherwise be inspected and
        raise NotFound, bubbling up as a bare 500 on the proxy path. Treat a
        vanished container as "unknown" (drop the stale ref, return None) so the
        proxy resolves a clean ``RunnerNotReachableError`` and the control plane
        drives a credentialed rebuild.
        """
        ref = self._refs.get(app_id)
        if ref is None:
            return None
        if await self._index.find_by_app(app_id) != ref.runtime_id:
            self._refs.pop(app_id, None)
            return None
        return await self._runtime.inspect(ref.runtime_id)

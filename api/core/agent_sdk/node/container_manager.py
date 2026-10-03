"""Concurrency-safe lifecycle manager for role-scoped App containers."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


class _RuntimeLike(Protocol):
    async def ensure_instance(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> RuntimeRef: ...
    async def start(self, runtime_id: str) -> None: ...
    async def stop(self, runtime_id: str) -> None: ...
    async def destroy(self, runtime_id: str) -> None: ...
    async def inspect(self, runtime_id: str) -> RuntimeStatus: ...


class _ContainerIndex(Protocol):
    async def find(
        self,
        key: RuntimeInstanceKey,
        instance_id: str | None = None,
        generation: int | None = None,
    ) -> IndexedContainer | None: ...


@dataclass(frozen=True)
class IndexedContainer:
    runtime_id: str
    data_path: str


@dataclass(frozen=True)
class _GenerationRef:
    ref: RuntimeRef
    instance_id: str
    generation: int
    data_path: str


class RuntimeIdentityConflictError(RuntimeError):
    """A different physical instance already owns the logical runtime key."""


class ContainerManager:
    """Serialize lifecycle operations per logical runtime instance."""

    def __init__(self, *, runtime: _RuntimeLike, index: _ContainerIndex) -> None:
        self._runtime = runtime
        self._index = index
        self._locks: dict[RuntimeInstanceKey, asyncio.Lock] = {}
        self._refs: dict[RuntimeInstanceKey, _GenerationRef] = {}

    def _lock_for(self, key: RuntimeInstanceKey) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def ensure(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> RuntimeRef:
        async with self._lock_for(key):
            replaced_existing = False
            cached = self._refs.get(key)
            if cached is not None:
                if cached.instance_id != instance_id:
                    raise RuntimeIdentityConflictError(
                        f"runtime key {key.app_id}/{key.role.value} is owned by another instance"
                    )
                if cached.generation > generation:
                    return cached.ref
                if (
                    cached.instance_id == instance_id
                    and cached.generation == generation
                    and (indexed := await self._index.find(key, instance_id, generation)) is not None
                    and indexed.runtime_id == cached.ref.runtime_id
                ):
                    return cached.ref
                if (
                    indexed := await self._index.find(key, cached.instance_id, cached.generation)
                ) is not None and indexed.runtime_id == cached.ref.runtime_id:
                    await self._runtime.destroy(cached.ref.runtime_id)
                    replaced_existing = True
                self._refs.pop(key, None)

            existing = None if replaced_existing else await self._index.find(key, instance_id, generation)
            if existing is not None:
                if existing.data_path != data_path:
                    raise RuntimeIdentityConflictError(f"runtime path mismatch for {key.app_id}/{key.role.value}")
                ref = RuntimeRef(runtime_backend="docker", runtime_id=existing.runtime_id)
                self._refs[key] = _GenerationRef(
                    ref=ref, instance_id=instance_id, generation=generation, data_path=data_path
                )
                return ref

            if not replaced_existing and await self._index.find(key) is not None:
                raise RuntimeIdentityConflictError(
                    f"runtime key {key.app_id}/{key.role.value} is owned by another instance"
                )

            ref = await self._runtime.ensure_instance(
                key,
                instance_id,
                node_id,
                data_path,
                generation,
                runtime_env=runtime_env,
            )
            self._refs[key] = _GenerationRef(
                ref=ref, instance_id=instance_id, generation=generation, data_path=data_path
            )
            return ref

    async def data_path(
        self,
        key: RuntimeInstanceKey,
        *,
        instance_id: str,
        generation: int,
    ) -> str | None:
        async with self._lock_for(key):
            cached = self._refs.get(key)
            if cached is not None:
                if cached.instance_id != instance_id or cached.generation != generation:
                    return None
                return cached.data_path
            indexed = await self._index.find(key, instance_id, generation)
            if indexed is None:
                return None
            ref = RuntimeRef(runtime_backend="docker", runtime_id=indexed.runtime_id)
            self._refs[key] = _GenerationRef(
                ref=ref,
                instance_id=instance_id,
                generation=generation,
                data_path=indexed.data_path,
            )
            return indexed.data_path

    async def stop(self, key: RuntimeInstanceKey) -> None:
        async with self._lock_for(key):
            cached = self._refs.get(key)
            if cached is not None:
                await self._runtime.stop(cached.ref.runtime_id)

    async def destroy(
        self,
        key: RuntimeInstanceKey,
        *,
        instance_id: str | None = None,
        generation: int | None = None,
        expected_data_path: str | None = None,
    ) -> str | None:
        async with self._lock_for(key):
            cached = self._refs.get(key)
            if cached is None:
                if instance_id is None or generation is None:
                    return None
                indexed = await self._index.find(key, instance_id, generation)
                if indexed is None:
                    return None
                cached = _GenerationRef(
                    ref=RuntimeRef(runtime_backend="docker", runtime_id=indexed.runtime_id),
                    instance_id=instance_id,
                    generation=generation,
                    data_path=indexed.data_path,
                )
                self._refs[key] = cached
            if instance_id is not None and cached.instance_id != instance_id:
                return
            if generation is not None and cached.generation > generation:
                return
            if expected_data_path is not None and cached.data_path != expected_data_path:
                raise RuntimeIdentityConflictError(f"runtime path mismatch for {key.app_id}/{key.role.value}")
            if (
                indexed := await self._index.find(key, cached.instance_id, cached.generation)
            ) is None or indexed.runtime_id != cached.ref.runtime_id:
                self._refs.pop(key, None)
                return
            self._refs.pop(key, None)
            await self._runtime.destroy(cached.ref.runtime_id)
            return cached.data_path

    def runtime_identity(self, key: RuntimeInstanceKey) -> tuple[str, int] | None:
        cached = self._refs.get(key)
        if cached is None:
            return None
        return cached.instance_id, cached.generation

    async def self_check(self, key: RuntimeInstanceKey) -> RuntimeStatus | None:
        cached = self._refs.get(key)
        if cached is None:
            return None
        if (
            indexed := await self._index.find(key, cached.instance_id, cached.generation)
        ) is None or indexed.runtime_id != cached.ref.runtime_id:
            self._refs.pop(key, None)
            return None
        return await self._runtime.inspect(cached.ref.runtime_id)

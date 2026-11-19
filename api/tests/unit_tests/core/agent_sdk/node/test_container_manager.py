"""Tests for the Node Agent runtime logic (Task 8): container manager, heartbeat, proxy.

All I/O is faked — a fake AppRuntime records create/ensure calls, a fake Redis
state records heartbeats, and a fake Runner client yields canned SSE chunks — so
concurrency de-duplication, node registration, and stream forwarding are asserted
deterministically without Docker, Redis, or the network.
"""

from __future__ import annotations

import asyncio

import pytest

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node.container_manager import ContainerManager, IndexedContainer, RuntimeIdentityConflictError
from core.agent_sdk.node.heartbeat import Heartbeat
from core.agent_sdk.node.self_config import NodeSelfConfig


class FakeRuntime:
    """Fake AppRuntime that records ensure/start/stop/destroy and existing instances."""

    def __init__(self) -> None:
        self.create_calls = 0
        self.ensure_calls = 0
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.destroyed: list[str] = []
        self.ensure_env: list[dict[str, str] | None] = []
        self._existing: dict[RuntimeInstanceKey, str] = {}

    async def ensure_instance(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> RuntimeRef:
        self.ensure_calls += 1
        self.ensure_env.append(runtime_env)
        if key not in self._existing:
            # simulate a slow create so concurrent callers overlap in the critical section
            await asyncio.sleep(0)
            self.create_calls += 1
            self._existing[key] = f"cid-{key.app_id}-{key.role.value}"
        return RuntimeRef(runtime_backend="docker", runtime_id=self._existing[key])

    async def start(self, runtime_id: str) -> None:
        self.started.append(runtime_id)

    async def stop(self, runtime_id: str) -> None:
        self.stopped.append(runtime_id)

    async def destroy(self, runtime_id: str) -> None:
        self.destroyed.append(runtime_id)
        self._existing.clear()

    async def inspect(self, runtime_id: str) -> RuntimeStatus:
        return RuntimeStatus(runtime_id=runtime_id, running=True, healthy=True, endpoint="127.0.0.1:49001")


class FakeContainerIndex:
    """Fake label-based lookup: reports whether a container already exists for an app."""

    def __init__(self) -> None:
        self.existing: dict[RuntimeInstanceKey, tuple[str, str, int, str]] = {}

    async def find(
        self, key: RuntimeInstanceKey, instance_id: str | None = None, generation: int | None = None
    ) -> IndexedContainer | None:
        binding = self.existing.get(key)
        if binding is None:
            return None
        runtime_id, bound_instance_id, bound_generation, data_path = binding
        if instance_id is not None and instance_id != bound_instance_id:
            return None
        if generation is not None and generation != bound_generation:
            return None
        return IndexedContainer(runtime_id=runtime_id, data_path=data_path)

    def register(
        self,
        key: RuntimeInstanceKey,
        runtime_id: str,
        *,
        instance_id: str = "instance-1",
        generation: int = 3,
        data_path: str = "/data/agent-apps/app-1",
    ) -> None:
        self.existing[key] = (runtime_id, instance_id, generation, data_path)


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


# --- ContainerManager: single container under concurrency (plan Step 1) ------


def test_ensure_is_single_container_under_concurrency() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        refs = await asyncio.gather(
            *[manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3) for _ in range(5)]
        )
        assert runtime.create_calls == 1
        assert all(r.runtime_id == "cid-app-1-preview" for r in refs)

    asyncio.run(run())


def test_ensure_reuses_existing_container_from_label() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        index.register(_key(), "cid-existing")
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        assert ref.runtime_id == "cid-existing"
        assert runtime.create_calls == 0  # label re-check found it, no create

    asyncio.run(run())


def test_ensure_reuses_cached_ref_when_container_still_present() -> None:
    """The fast path (cached ref) must survive when the container is still there:
    validating against the label index must not force a needless rebuild."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        first = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), first.runtime_id)  # label now reflects the live container

        second = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        assert second.runtime_id == first.runtime_id
        assert runtime.create_calls == 1  # reused, not rebuilt

    asyncio.run(run())


def test_ensure_rebuilds_when_cached_container_was_removed_out_of_band() -> None:
    """Regression: a cached ref whose container was removed (docker rm / prune /
    reap) must not be returned as a dead reference — ensure drops it and rebuilds,
    instead of handing back an id that every downstream inspect fails on."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        first = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), first.runtime_id)

        # Container vanishes out-of-band: label index no longer finds it, and the
        # runtime is free to hand out a fresh id on the next create.
        index.existing.pop(_key(), None)
        runtime._existing.clear()

        rebuilt = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        assert runtime.create_calls == 2  # stale ref rejected → rebuilt
        assert rebuilt.runtime_id == "cid-app-1-preview"

    asyncio.run(run())


def test_ensure_forwards_runtime_env_to_runtime() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        env = {"AGENT_RUNNER_MODEL": "claude-opus-4-5", "ANTHROPIC_API_KEY": "sk-x"}
        await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3, runtime_env=env)
        assert runtime.ensure_env == [env]

    asyncio.run(run())


def test_ensure_defaults_runtime_env_to_none_when_unset() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        assert runtime.ensure_env == [None]

    asyncio.run(run())


def test_stop_and_destroy_delegate() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), ref.runtime_id)  # label reflects the live container
        await manager.stop(_key())
        assert runtime.stopped == [ref.runtime_id]
        await manager.destroy(_key(), generation=3)
        assert runtime.destroyed == [ref.runtime_id]

    asyncio.run(run())


def test_stop_falls_back_to_label_lookup_when_refs_drifted() -> None:
    """A 方案兜底: 内存 refs 漂移(重启/索引错位)时仍按 (app, role) label 停容器。"""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        # 容器物理存在(索引里有), 但 manager._refs 已漂移丢失
        index.existing[_key()] = ("cid-app-1-preview", "instance-1", 3, "/data/app-1")
        await manager.stop(_key())
        assert runtime.stopped == ["cid-app-1-preview"]

    asyncio.run(run())


def test_self_check_reports_runtime_status() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), ref.runtime_id)  # label reflects the live container
        status = await manager.self_check(_key())
        assert status is not None
        assert status.running is True

    asyncio.run(run())


def test_self_check_drops_stale_ref_when_container_gone() -> None:
    """Regression (mid-session docker rm, node not restarted): a cached ref whose
    container was removed out-of-band must NOT be inspected — that raises docker
    NotFound and bubbles up as a bare 500 on the proxy path. self_check validates
    against the label index first (like ensure), drops the stale ref, and returns
    None so the proxy resolves a clean RunnerNotReachableError instead."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), ref.runtime_id)

        # Container vanishes out-of-band: label index no longer finds it. Make a
        # bare inspect blow up the way docker-py does for a removed container, to
        # prove self_check never calls it.
        index.existing.pop(_key(), None)

        async def _boom(_runtime_id: str):
            raise AssertionError("self_check must not inspect a stale (removed) container")

        runtime.inspect = _boom  # type: ignore[assignment]

        status = await manager.self_check(_key())
        assert status is None
        # The stale ref is dropped so a later credentialed ensure rebuilds cleanly.
        assert manager._refs.get(_key()) is None

    asyncio.run(run())


def test_destroy_is_noop_when_container_already_gone() -> None:
    """Regression (缺口 B): recreate → destroy on a container removed out-of-band
    must be idempotent. destroy validates against the label index and only drops
    the cached ref (no runtime.destroy), so the recreate path does not 500 and the
    credentialed ensure that follows can rebuild."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), ref.runtime_id)

        # Container is gone: label index no longer finds it.
        index.existing.pop(_key(), None)

        await manager.destroy(_key(), generation=3)  # must not raise
        assert runtime.destroyed == []  # nothing to destroy — container already gone
        assert manager._refs.get(_key()) is None

    asyncio.run(run())


def test_destroy_delegates_when_container_present() -> None:
    """The normal path is unchanged: a live container (label index confirms) is
    torn down through the runtime."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/agent-apps/app-1", 3)
        index.register(_key(), ref.runtime_id)

        await manager.destroy(_key(), generation=3)
        assert runtime.destroyed == [ref.runtime_id]
        assert manager._refs.get(_key()) is None

    asyncio.run(run())


def test_same_app_roles_have_independent_container_refs() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        preview = await manager.ensure(_key(), "instance-preview", "node-a", "/data/preview/app-1", 1)
        published_key = _key(RuntimeRole.PUBLISHED)
        published = await manager.ensure(published_key, "instance-published", "node-a", "/data/published/app-1", 1)

        assert preview.runtime_id == "cid-app-1-preview"
        assert published.runtime_id == "cid-app-1-published"
        assert runtime.create_calls == 2
        assert set(manager._refs) == {_key(), published_key}

    asyncio.run(run())


def test_new_generation_ensure_destroys_old_container_before_create() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        old = await manager.ensure(_key(), "instance-1", "node-a", "/data/preview/app-1", 1)
        index.register(_key(), old.runtime_id, generation=1)

        new = await manager.ensure(_key(), "instance-1", "node-a", "/data/preview/app-1", 2)

        assert runtime.destroyed == [old.runtime_id]
        assert runtime.create_calls == 2
        assert manager._refs[_key()].generation == 2
        assert new.runtime_id == "cid-app-1-preview"

    asyncio.run(run())


def test_delayed_old_instance_ensure_cannot_replace_current_instance() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        current = await manager.ensure(_key(), "instance-b", "node-a", "/data/preview/app-1", 0)
        index.register(_key(), current.runtime_id)

        with pytest.raises(RuntimeIdentityConflictError):
            await manager.ensure(_key(), "instance-a", "node-a", "/data/preview/app-1", 0)

        assert runtime.destroyed == []
        assert manager._refs[_key()].instance_id == "instance-b"
        assert manager._refs[_key()].ref == current

    asyncio.run(run())


def test_cache_empty_but_other_identity_container_fails_closed() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        index.register(_key(), "cid-instance-b", instance_id="instance-b", generation=0)
        manager = ContainerManager(runtime=runtime, index=index)

        with pytest.raises(RuntimeIdentityConflictError):
            await manager.ensure(_key(), "instance-a", "node-a", "/data/preview/app-1", 0)

        assert runtime.create_calls == 0
        assert runtime.destroyed == []

    asyncio.run(run())


def test_destroy_instance_id_mismatch_does_not_remove_container() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/preview/app-1", 3)
        index.register(
            _key(),
            ref.runtime_id,
            instance_id="instance-1",
            generation=3,
            data_path="/data/preview/app-1",
        )

        # The worker no longer sends a path on the wire — the node derives its own
        # {apps_root}/{role}/{app_id} layout, so the cross-instance fence is the
        # instance_id, not a matched path: a destroy under a different instance_id
        # must not touch the bound container.
        await manager.destroy(_key(), instance_id="instance-other", generation=3)

        assert runtime.destroyed == []
        assert manager._refs[_key()].ref == ref

    asyncio.run(run())


def test_cache_empty_destroy_recovers_exact_indexed_binding() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        index.register(
            _key(),
            "cid-existing",
            instance_id="instance-1",
            generation=3,
            data_path="/data/preview/app-1",
        )
        manager = ContainerManager(runtime=runtime, index=index)

        path = await manager.destroy(_key(), instance_id="instance-1", generation=3)

        assert path == "/data/preview/app-1"
        assert runtime.destroyed == ["cid-existing"]
        assert manager._refs.get(_key()) is None

    asyncio.run(run())


def test_cache_empty_files_binding_recovers_path_from_index() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        index.register(
            _key(),
            "cid-existing",
            instance_id="instance-1",
            generation=3,
            data_path="/data/preview/app-1",
        )
        manager = ContainerManager(runtime=runtime, index=index)

        path = await manager.data_path(_key(), instance_id="instance-1", generation=3)

        assert path == "/data/preview/app-1"
        assert manager._refs[_key()].data_path == path

    asyncio.run(run())


def test_stale_generation_destroy_does_not_remove_newer_container() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure(_key(), "instance-1", "node-a", "/data/preview/app-1", 5)
        index.register(_key(), ref.runtime_id)

        await manager.destroy(_key(), generation=4)

        assert runtime.destroyed == []
        assert manager._refs[_key()].ref == ref

    asyncio.run(run())


# --- Heartbeat ---------------------------------------------------------------


class FakeRedisState:
    def __init__(self) -> None:
        self.heartbeats: list[tuple[str, object]] = []

    async def record_node_heartbeat(self, node_id: str, resource) -> None:
        self.heartbeats.append((node_id, resource))


class FakeNodeRegistrar:
    def __init__(self) -> None:
        self.registered: list[tuple[str, str]] = []

    async def register(self, node_id: str, internal_url: str) -> None:
        self.registered.append((node_id, internal_url))


def test_heartbeat_registers_node_and_reports_once() -> None:
    async def run() -> None:
        redis_state = FakeRedisState()
        registrar = FakeNodeRegistrar()
        holder = NodeSelfConfig(physical_node_id="node-a", internal_url="http://10.0.0.1:8100")
        heartbeat = Heartbeat(
            holder=holder,
            redis_state=redis_state,
            registrar=registrar,
            resource_sampler=lambda: {"disk_free_pct": 40.0, "disk_free_gb": 100.0},
            interval_seconds=10,
        )
        await heartbeat.register()
        assert registrar.registered == [("node-a", "http://10.0.0.1:8100")]

        await heartbeat.beat_once()
        assert len(redis_state.heartbeats) == 1
        node_id, resource = redis_state.heartbeats[0]
        assert node_id == "node-a"
        assert resource.disk_free_pct == 40.0
        assert resource.internal_url == "http://10.0.0.1:8100"

    asyncio.run(run())


# --- RunnerProxy -------------------------------------------------------------
# RunnerProxy has its own focused suite in test_runner_proxy.py (endpoint
# resolution, ensure-before-reach, stop/list/get, not-reachable). It is not a
# ContainerManager concern, so it is not re-tested here.

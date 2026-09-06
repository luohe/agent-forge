"""Tests for the Node Agent runtime logic (Task 8): container manager, heartbeat, proxy.

All I/O is faked — a fake AppRuntime records create/ensure calls, a fake Redis
state records heartbeats, and a fake Runner client yields canned SSE chunks — so
concurrency de-duplication, node registration, and stream forwarding are asserted
deterministically without Docker, Redis, or the network.
"""

from __future__ import annotations

import asyncio

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.node.container_manager import ContainerManager
from core.agent_sdk.node.heartbeat import Heartbeat, NodeIdentity


class FakeRuntime:
    """Fake AppRuntime that records ensure/start/stop/destroy and existing instances."""

    def __init__(self) -> None:
        self.create_calls = 0
        self.ensure_calls = 0
        self.started: list[str] = []
        self.stopped: list[str] = []
        self.destroyed: list[str] = []
        self.ensure_env: list[dict[str, str] | None] = []
        self._existing: str | None = None

    async def ensure_instance(
        self, app_id: str, node_id: str, data_path: str, runtime_env: dict[str, str] | None = None
    ) -> RuntimeRef:
        self.ensure_calls += 1
        self.ensure_env.append(runtime_env)
        if self._existing is None:
            # simulate a slow create so concurrent callers overlap in the critical section
            await asyncio.sleep(0)
            self.create_calls += 1
            self._existing = f"cid-{app_id}"
        return RuntimeRef(runtime_backend="docker", runtime_id=self._existing)

    async def start(self, runtime_id: str) -> None:
        self.started.append(runtime_id)

    async def stop(self, runtime_id: str) -> None:
        self.stopped.append(runtime_id)

    async def destroy(self, runtime_id: str) -> None:
        self.destroyed.append(runtime_id)
        self._existing = None

    async def inspect(self, runtime_id: str) -> RuntimeStatus:
        return RuntimeStatus(runtime_id=runtime_id, running=True, healthy=True, endpoint="127.0.0.1:49001")


class FakeContainerIndex:
    """Fake label-based lookup: reports whether a container already exists for an app."""

    def __init__(self) -> None:
        self.existing: dict[str, str] = {}

    async def find_by_app(self, app_id: str) -> str | None:
        return self.existing.get(app_id)

    def register(self, app_id: str, runtime_id: str) -> None:
        self.existing[app_id] = runtime_id


# --- ContainerManager: single container under concurrency (plan Step 1) ------


def test_ensure_is_single_container_under_concurrency() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        refs = await asyncio.gather(*[manager.ensure("app-1", "node-a", "/data/agent-apps/app-1") for _ in range(5)])
        assert runtime.create_calls == 1
        assert all(r.runtime_id == "cid-app-1" for r in refs)

    asyncio.run(run())


def test_ensure_reuses_existing_container_from_label() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        index.register("app-1", "cid-existing")
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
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
        first = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", first.runtime_id)  # label now reflects the live container

        second = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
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
        first = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", first.runtime_id)

        # Container vanishes out-of-band: label index no longer finds it, and the
        # runtime is free to hand out a fresh id on the next create.
        index.existing.pop("app-1", None)
        runtime._existing = None

        rebuilt = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        assert runtime.create_calls == 2  # stale ref rejected → rebuilt
        assert rebuilt.runtime_id == "cid-app-1"

    asyncio.run(run())


def test_ensure_forwards_runtime_env_to_runtime() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        env = {"AGENT_RUNNER_MODEL": "claude-opus-4-5", "ANTHROPIC_API_KEY": "sk-x"}
        await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1", runtime_env=env)
        assert runtime.ensure_env == [env]

    asyncio.run(run())


def test_ensure_defaults_runtime_env_to_none_when_unset() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        manager = ContainerManager(runtime=runtime, index=FakeContainerIndex())
        await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        assert runtime.ensure_env == [None]

    asyncio.run(run())


def test_stop_and_destroy_delegate() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", ref.runtime_id)  # label reflects the live container
        await manager.stop("app-1")
        assert runtime.stopped == [ref.runtime_id]
        await manager.destroy("app-1")
        assert runtime.destroyed == [ref.runtime_id]

    asyncio.run(run())


def test_self_check_reports_runtime_status() -> None:
    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", ref.runtime_id)  # label reflects the live container
        status = await manager.self_check("app-1")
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
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", ref.runtime_id)

        # Container vanishes out-of-band: label index no longer finds it. Make a
        # bare inspect blow up the way docker-py does for a removed container, to
        # prove self_check never calls it.
        index.existing.pop("app-1", None)

        async def _boom(_runtime_id: str):
            raise AssertionError("self_check must not inspect a stale (removed) container")

        runtime.inspect = _boom  # type: ignore[assignment]

        status = await manager.self_check("app-1")
        assert status is None
        # The stale ref is dropped so a later credentialed ensure rebuilds cleanly.
        assert manager._refs.get("app-1") is None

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
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", ref.runtime_id)

        # Container is gone: label index no longer finds it.
        index.existing.pop("app-1", None)

        await manager.destroy("app-1")  # must not raise
        assert runtime.destroyed == []  # nothing to destroy — container already gone
        assert manager._refs.get("app-1") is None

    asyncio.run(run())


def test_destroy_delegates_when_container_present() -> None:
    """The normal path is unchanged: a live container (label index confirms) is
    torn down through the runtime."""

    async def run() -> None:
        runtime = FakeRuntime()
        index = FakeContainerIndex()
        manager = ContainerManager(runtime=runtime, index=index)
        ref = await manager.ensure("app-1", "node-a", "/data/agent-apps/app-1")
        index.register("app-1", ref.runtime_id)

        await manager.destroy("app-1")
        assert runtime.destroyed == [ref.runtime_id]
        assert manager._refs.get("app-1") is None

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
        identity = NodeIdentity(node_id="node-a", internal_url="http://10.0.0.1:8100")
        heartbeat = Heartbeat(
            identity=identity,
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

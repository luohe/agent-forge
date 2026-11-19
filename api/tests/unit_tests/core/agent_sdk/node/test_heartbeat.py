"""Tests for core.agent_sdk.node.heartbeat — holder-driven identity.

agent-node-logical-binding: the Heartbeat no longer owns a fixed
``NodeIdentity``; it reads its effective identity from the ``NodeSelfConfig``
holder (physical id while unbound, logical id once bound), follows the
register fast-path config, deletes stale keys on identity switches, and keeps
beating regardless of ``service_state`` (心跳只反映进程活性). There is no
config-pull loop — self-config arrives via register / push.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError

from core.agent_sdk.adapters.http_node_config_pull import PulledSelfConfig
from core.agent_sdk.node.heartbeat import Heartbeat
from core.agent_sdk.node.self_config import NodeSelfConfig

PHYSICAL = "node-a"
URL = "http://10.0.0.1:8000"


class _FakeRedis:
    """Records beats and raises ``RedisError`` on the first ``failures`` of them."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.calls = 0
        self.errors = 0
        self.node_ids: list[str] = []

    async def record_node_heartbeat(self, node_id: str, resource) -> None:
        self.calls += 1
        self.node_ids.append(node_id)
        if self.calls <= self.failures:
            self.errors += 1
            raise RedisError("redis unavailable")


class _FakeRegistrar:
    """Raises on the first ``failures`` register calls, then returns ``config``."""

    def __init__(self, failures: int = 0, config: PulledSelfConfig | None = None) -> None:
        self.failures = failures
        self.config = config
        self.calls = 0
        self.calls_args: list[tuple[str, str]] = []

    async def register(self, physical_node_id: str, internal_url: str) -> PulledSelfConfig | None:
        self.calls += 1
        self.calls_args.append((physical_node_id, internal_url))
        if self.calls <= self.failures:
            raise RuntimeError("console api down")
        return self.config


class _FakeCleaner:
    """Records which stale node ids the heartbeat asked to delete."""

    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def __call__(self, node_id: str) -> None:
        self.deleted.append(node_id)


def _holder() -> NodeSelfConfig:
    return NodeSelfConfig(physical_node_id=PHYSICAL, internal_url=URL)


def _build_heartbeat(
    redis_state: _FakeRedis,
    *,
    holder: NodeSelfConfig | None = None,
    registrar: _FakeRegistrar | None = None,
    key_cleaner: Callable[[str], Awaitable[None]] | None = None,
    interval_seconds: int = 0,
    register_retry_initial_seconds: float = 0.0,
    resource_sampler=lambda: {"disk_free_pct": 55.5},
) -> Heartbeat:
    return Heartbeat(
        holder=holder or _holder(),
        redis_state=redis_state,
        registrar=registrar or _FakeRegistrar(),
        resource_sampler=resource_sampler,
        key_cleaner=key_cleaner,
        interval_seconds=interval_seconds,
        register_retry_initial_seconds=register_retry_initial_seconds,
        register_retry_max_seconds=1.0,
    )


async def _wait_for(condition, *, timeout_iters: int = 200) -> bool:
    for _ in range(timeout_iters):
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


def test_beat_loop_survives_transient_redis_failure() -> None:
    """A failed beat must not kill the loop; it keeps beating once Redis recovers."""

    async def run() -> None:
        redis = _FakeRedis(failures=2)
        heartbeat = _build_heartbeat(redis)

        await heartbeat.start()
        assert await _wait_for(lambda: redis.calls >= 4)

        await heartbeat.stop()

        assert redis.errors == 2
        assert redis.calls >= 4

    asyncio.run(run())


def test_beat_loop_stops_cleanly_on_cancellation() -> None:
    """Cancellation (node shutdown) propagates and stop() rejoins the tasks."""

    async def run() -> None:
        redis = _FakeRedis(failures=0)
        heartbeat = _build_heartbeat(redis)

        await heartbeat.start()
        task = heartbeat._task
        register_task = heartbeat._register_task
        assert task is not None
        assert register_task is not None
        await asyncio.sleep(0.03)

        await heartbeat.stop()
        assert task.cancelled()
        assert register_task.done()

    asyncio.run(run())


def test_registration_retries_until_control_plane_recovers() -> None:
    """A startup register failure must not abort; it retries and eventually lands."""

    async def run() -> None:
        registrar = _FakeRegistrar(failures=2)
        redis = _FakeRedis(failures=0)
        heartbeat = _build_heartbeat(redis, registrar=registrar)

        await heartbeat.start()
        assert await _wait_for(lambda: registrar.calls >= 3)

        await heartbeat.stop()

        assert registrar.calls >= 3

    asyncio.run(run())


def test_beat_loop_is_killed_by_non_redis_error() -> None:
    """A programming/config error (not a Redis outage) stops the loop loudly.

    Guards the intent that only ``RedisError`` is treated as a retryable transient
    fault; a bad resource sample must not be silently retried forever.
    """

    async def run() -> None:
        def bad_sampler() -> dict:
            raise ValueError("sample exploded")

        heartbeat = _build_heartbeat(_FakeRedis(failures=0), resource_sampler=bad_sampler)

        await heartbeat.start()
        task = heartbeat._task
        assert task is not None
        assert await _wait_for(lambda: task.done())

        await heartbeat.stop()
        assert isinstance(task.exception(), ValueError)

    asyncio.run(run())


# --- holder-driven effective identity ---------------------------------------


def test_register_sends_bootstrap_identity_not_effective_identity() -> None:
    """注册只出物理身份 + internal_url，不带任何逻辑节点归属。"""

    async def run() -> None:
        registrar = _FakeRegistrar()
        heartbeat = _build_heartbeat(_FakeRedis(), registrar=registrar)

        await heartbeat.register()

        assert registrar.calls_args == [(PHYSICAL, URL)]

    asyncio.run(run())


def test_beat_once_writes_under_effective_identity() -> None:
    """未绑定写物理 id；绑定后写逻辑 id。"""

    async def run() -> None:
        redis = _FakeRedis()
        holder = _holder()
        heartbeat = _build_heartbeat(redis, holder=holder)

        await heartbeat.beat_once()
        assert redis.node_ids == [PHYSICAL]

        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)
        await heartbeat.beat_once()
        assert redis.node_ids == [PHYSICAL, "prod-a"]

    asyncio.run(run())


def test_register_fast_path_applies_bound_config_and_switches_immediately() -> None:
    """启动快路径：register 返回的 config 直接落持有器，身份切换后立刻写新 key。"""

    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        config = PulledSelfConfig(
            bound=True,
            logical_node_id="prod-a",
            service_state="serving",
            platform_config={"workspace_file_max_bytes": 1024},
        )
        registrar = _FakeRegistrar(config=config)
        holder = _holder()
        heartbeat = _build_heartbeat(redis, holder=holder, registrar=registrar, key_cleaner=cleaner)

        await heartbeat.register()

        assert holder.bound is True
        assert holder.effective_node_id == "prod-a"
        assert holder.platform_config == {"workspace_file_max_bytes": 1024}
        # 身份从物理切到逻辑：旧物理 key 删除，新逻辑 key 立即写（不等下一个 tick）。
        assert cleaner.deleted == [PHYSICAL]
        assert redis.node_ids == ["prod-a"]

    asyncio.run(run())


def test_unbound_register_response_keeps_physical_identity_without_extra_writes() -> None:
    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        registrar = _FakeRegistrar(config=PulledSelfConfig(bound=False))
        heartbeat = _build_heartbeat(redis, registrar=registrar, key_cleaner=cleaner)

        await heartbeat.register()

        assert cleaner.deleted == []
        assert redis.node_ids == []

    asyncio.run(run())


def test_offline_still_beats_during_offline_service_state() -> None:
    """service_state=offline 不停写心跳（心跳=进程活性，与上线/下线无关）。"""

    async def run() -> None:
        redis = _FakeRedis()
        holder = _holder()
        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        heartbeat = _build_heartbeat(redis, holder=holder)

        await heartbeat.start()
        assert await _wait_for(lambda: redis.calls >= 3)
        await heartbeat.stop()

        assert redis.calls >= 3
        assert redis.node_ids.count("prod-a") >= 1

    asyncio.run(run())


def test_register_offline_config_still_beats_new_identity() -> None:
    """register 返回 offline 配置：删旧 key 后仍写新身份心跳（下线不停写）。"""

    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        holder = _holder()
        registrar = _FakeRegistrar(
            config=PulledSelfConfig(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        )
        heartbeat = _build_heartbeat(redis, holder=holder, registrar=registrar, key_cleaner=cleaner)

        await heartbeat.register()

        assert cleaner.deleted == [PHYSICAL]
        assert "prod-a" in redis.node_ids

    asyncio.run(run())


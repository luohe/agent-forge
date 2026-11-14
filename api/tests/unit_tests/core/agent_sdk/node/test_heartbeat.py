"""Tests for core.agent_sdk.node.heartbeat — holder-driven identity.

agent-node-logical-binding: the Heartbeat no longer owns a fixed
``NodeIdentity``; it reads its effective identity from the ``NodeSelfConfig``
holder (physical id while unbound, logical id once bound), follows the
register fast-path config, runs config-pull every N beats (~30s at the 10s
interval), deletes stale keys on identity switches, and stops beating while
``service_state == "offline"`` without ever stopping config-pull.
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


class _FakePuller:
    """Always returns ``config`` from pull() (None = pull failure placeholder)."""

    def __init__(self, config: PulledSelfConfig | None) -> None:
        self.config = config
        self.calls = 0

    async def pull(self) -> PulledSelfConfig | None:
        self.calls += 1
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
    config_puller: _FakePuller | None = None,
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
        config_puller=config_puller,
        key_cleaner=key_cleaner,
        interval_seconds=interval_seconds,
        config_pull_every_ticks=3,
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


def test_config_pull_identity_switch_deletes_old_keys_and_beats_new_identity() -> None:
    """绑定到达后：旧物理 key 被删除，心跳切换到逻辑 id 并持续。"""

    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        puller = _FakePuller(
            PulledSelfConfig(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)
        )
        heartbeat = _build_heartbeat(redis, config_puller=puller, key_cleaner=cleaner)

        await heartbeat.start()
        assert await _wait_for(lambda: redis.node_ids and redis.node_ids[-1] == "prod-a")

        await heartbeat.stop()

        # 先以物理 id 心跳，拉到绑定后一次性切换；清理只发生一次（重复 pull 不重复切）。
        assert PHYSICAL in redis.node_ids
        assert cleaner.deleted == [PHYSICAL]
        assert puller.calls >= 1

    asyncio.run(run())


def test_config_pull_failure_keeps_beating_on_cached_config() -> None:
    """ADR-2：console 不可达时 pull 返回 None，沿用内存缓存，心跳不中断。"""

    async def run() -> None:
        redis = _FakeRedis()
        puller = _FakePuller(None)  # None = pull failed
        heartbeat = _build_heartbeat(redis, config_puller=puller)

        await heartbeat.start()
        assert await _wait_for(lambda: puller.calls >= 2)

        await heartbeat.stop()

        assert redis.calls >= 6  # pull 失败不阻塞心跳
        assert heartbeat._holder.effective_node_id == PHYSICAL

    asyncio.run(run())


def test_config_pull_runs_every_third_tick() -> None:
    """~10s 心跳 × 每 3 tick 一次 pull ≈ 30s cadence。"""

    async def run() -> None:
        redis = _FakeRedis()
        puller = _FakePuller(PulledSelfConfig(bound=False))
        heartbeat = _build_heartbeat(redis, config_puller=puller)

        await heartbeat.start()
        assert await _wait_for(lambda: puller.calls >= 2)

        # 第 3、6 个 tick 触发 pull；当第 2 次 pull 完成时至少已打 6 拍。
        assert redis.calls >= 6

        await heartbeat.stop()

    asyncio.run(run())


def test_offline_stops_beating_but_keeps_pulling() -> None:
    """service_state=offline：停写 Redis 心跳（等待~30s 自然过期），config-pull 继续。"""

    async def run() -> None:
        redis = _FakeRedis()
        holder = _holder()
        holder.apply_pull(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        puller = _FakePuller(
            PulledSelfConfig(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        )
        heartbeat = _build_heartbeat(redis, holder=holder, config_puller=puller)

        await heartbeat.start()
        assert await _wait_for(lambda: puller.calls >= 2)
        await asyncio.sleep(0.05)  # 再放几拍，确认始终未写心跳

        await heartbeat.stop()

        assert redis.calls == 0
        assert puller.calls >= 2

    asyncio.run(run())


def test_offline_identity_switch_does_not_write_new_key() -> None:
    """切换身份但新状态为 offline：删旧 key 收敛，不再为新身份写心跳。"""

    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        holder = _holder()
        puller = _FakePuller(
            PulledSelfConfig(bound=True, logical_node_id="prod-a", service_state="offline", platform_config=None)
        )
        heartbeat = _build_heartbeat(redis, holder=holder, config_puller=puller, key_cleaner=cleaner)

        await heartbeat.start()
        assert await _wait_for(lambda: puller.calls >= 1)
        assert await _wait_for(lambda: cleaner.deleted == [PHYSICAL])
        await asyncio.sleep(0.05)

        await heartbeat.stop()

        assert cleaner.deleted == [PHYSICAL]
        # 切换前可能有少量物理 id 心跳；切换后绝不再写新 id。
        assert "prod-a" not in redis.node_ids

    asyncio.run(run())


def test_repeated_identical_pull_does_not_retrigger_cleanup() -> None:
    """同样的 config 重复拉到，不得反复清理/重写（幂等）。"""

    async def run() -> None:
        redis = _FakeRedis()
        cleaner = _FakeCleaner()
        holder = _holder()
        config = PulledSelfConfig(bound=True, logical_node_id="prod-a", service_state="serving", platform_config=None)
        heartbeat = _build_heartbeat(redis, holder=holder, config_puller=_FakePuller(config), key_cleaner=cleaner)

        await heartbeat.start()
        assert await _wait_for(lambda: len(redis.node_ids) >= 10)

        await heartbeat.stop()

        assert cleaner.deleted == [PHYSICAL]  # 只切一次

    asyncio.run(run())

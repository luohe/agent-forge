"""Tests for core.agent_sdk.node.heartbeat — registration retry + the beat loop."""

from __future__ import annotations

import asyncio

from redis.exceptions import RedisError

from core.agent_sdk.node.heartbeat import Heartbeat, NodeIdentity


class _FakeRedis:
    """Records beats and raises ``RedisError`` on the first ``failures`` of them."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0
        self.errors = 0

    async def record_node_heartbeat(self, node_id: str, resource) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            self.errors += 1
            raise RedisError("redis unavailable")


class _FakeRegistrar:
    """Raises on the first ``failures`` register calls, then succeeds."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.calls = 0

    async def register(self, node_id: str, internal_url: str) -> None:
        self.calls += 1
        if self.calls <= self.failures:
            raise RuntimeError("console api down")


def _build_heartbeat(
    redis_state,
    *,
    registrar: _FakeRegistrar | None = None,
    interval_seconds: int = 0,
    register_retry_initial_seconds: float = 0.0,
) -> Heartbeat:
    return Heartbeat(
        identity=NodeIdentity(node_id="node-a", internal_url="http://10.0.0.1:8000"),
        redis_state=redis_state,
        registrar=registrar or _FakeRegistrar(),
        resource_sampler=lambda: {"disk_free_pct": 55.5},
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
    """A failed beat must not kill the loop; it keeps beating once Redis recovers.

    Regression for the "re-deploy ⇒ all nodes stuck 心跳异常" incident: when the
    control-plane Redis restarts, a node's beat loop used to crash on the first
    failed ``beat_once`` and never rebuilt the heartbeat key.
    """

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

        heartbeat = Heartbeat(
            identity=NodeIdentity(node_id="node-a", internal_url="http://10.0.0.1:8000"),
            redis_state=_FakeRedis(failures=0),
            registrar=_FakeRegistrar(),
            resource_sampler=bad_sampler,
            interval_seconds=0,
        )

        await heartbeat.start()
        task = heartbeat._task
        assert task is not None
        assert await _wait_for(lambda: task.done())

        await heartbeat.stop()
        assert isinstance(task.exception(), ValueError)

    asyncio.run(run())

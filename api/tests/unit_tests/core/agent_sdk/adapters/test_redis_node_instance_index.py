"""Tests for the Redis reverse index ``node_id → live instances`` (ADR-3).

Writes are best-effort (never raise); reads propagate client errors so the
registration sweep can tell "index empty" apart from "index unreadable" and
fall back to a DB scan.
"""

from __future__ import annotations

import pytest
from redis.exceptions import RedisError

from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex


class _FakeRedisClient:
    def __init__(self, *, broken: bool = False) -> None:
        self._sets: dict[str, set[bytes]] = {}
        self._broken = broken

    def _check(self) -> None:
        if self._broken:
            raise RedisError("connection refused")

    def sadd(self, key: str, *members: str) -> int:
        self._check()
        bucket = self._sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(member.encode() for member in members)
        return len(bucket) - before

    def srem(self, key: str, *members: str) -> int:
        self._check()
        bucket = self._sets.setdefault(key, set())
        before = len(bucket)
        bucket.difference_update(member.encode() for member in members)
        return before - len(bucket)

    def smembers(self, key: str) -> set[bytes]:
        self._check()
        return set(self._sets.get(key, set()))


def test_add_and_members_roundtrip() -> None:
    index = RedisNodeInstanceIndex(_FakeRedisClient())

    index.add("node-a", "inst-1")
    index.add_many("node-a", ["inst-2", "inst-3"])

    assert index.members("node-a") == {"inst-1", "inst-2", "inst-3"}


def test_membership_keys_are_scoped_per_node() -> None:
    index = RedisNodeInstanceIndex(_FakeRedisClient())
    index.add("node-a", "inst-1")
    index.add("node-b", "inst-2")

    assert index.members("node-a") == {"inst-1"}
    assert index.members("node-b") == {"inst-2"}
    assert index.members("node-ghost") == set()


def test_discard_removes_members_and_ignores_empty_batches() -> None:
    index = RedisNodeInstanceIndex(_FakeRedisClient())
    index.add_many("node-a", ["inst-1", "inst-2"])

    index.discard_many("node-a", ["inst-1"])
    index.discard("node-a", "inst-2")
    index.discard_many("node-a", [])  # no-op, must not raise

    assert index.members("node-a") == set()


def test_write_failures_are_best_effort() -> None:
    index = RedisNodeInstanceIndex(_FakeRedisClient(broken=True))

    index.add("node-a", "inst-1")  # logs, never raises
    index.add_many("node-a", ["inst-1"])
    index.discard("node-a", "inst-1")
    index.discard_many("node-a", ["inst-1"])


def test_read_failures_propagate_for_sweep_fallback() -> None:
    index = RedisNodeInstanceIndex(_FakeRedisClient(broken=True))

    with pytest.raises(RedisError):
        index.members("node-a")

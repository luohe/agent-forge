"""Unit tests for RedisTakeoverRegistry — HITL approval-authority gate (决策 4)."""

from __future__ import annotations

from redis.exceptions import RedisError

from core.agent_sdk.adapters.redis_takeover_registry import RedisTakeoverRegistry
from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    ResolvedRuntimeIdentity,
    RuntimePrincipal,
    RuntimeRole,
)


class _FakeRedis:
    """Minimal in-memory stand-in supporting set(ex=)/get and an error switch."""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.fail = False

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        if self.fail:
            raise RedisError("down")
        self.store[key] = value.encode("utf-8")

    def get(self, key: str):
        if self.fail:
            raise RedisError("down")
        return self.store.get(key)


def _identity(app_id: str = "app-1", role: RuntimeRole = RuntimeRole.PREVIEW) -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="t-1",
        app_id=app_id,
        agent_id="ag-1",
        config_identity=ConfigIdentity(
            role=role, source_kind="active_snapshot", source_id="s-1", version="1", fingerprint="fp-1"
        ),
    )


def _principal(actor_id: str, actor_type: str = "account") -> RuntimePrincipal:
    return RuntimePrincipal(tenant_id="t-1", actor_type=actor_type, actor_id=actor_id)


def test_recorded_principal_is_holder() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    reg.record(_identity(), _principal("u-1"), "sess-1")
    assert reg.is_holder(_identity(), _principal("u-1"), "sess-1") is True


def test_other_principal_is_not_holder() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    reg.record(_identity(), _principal("u-1"), "sess-1")
    assert reg.is_holder(_identity(), _principal("u-2"), "sess-1") is False


def test_latest_sender_takes_over() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    reg.record(_identity(), _principal("u-1"), "sess-1")
    reg.record(_identity(), _principal("u-2"), "sess-1")  # u-2 takes over
    assert reg.is_holder(_identity(), _principal("u-2"), "sess-1") is True
    assert reg.is_holder(_identity(), _principal("u-1"), "sess-1") is False


def test_unestablished_session_has_no_holder() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    assert reg.is_holder(_identity(), _principal("u-1"), "sess-none") is False


def test_holder_is_scoped_by_role_and_app() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    reg.record(_identity(role=RuntimeRole.PREVIEW), _principal("u-1"), "sess-1")
    # Same session id under a different role must not read the preview holder.
    assert reg.is_holder(_identity(role=RuntimeRole.PUBLISHED), _principal("u-1"), "sess-1") is False


def test_actor_type_is_part_of_identity() -> None:
    reg = RedisTakeoverRegistry(_FakeRedis())
    reg.record(_identity(), _principal("x", actor_type="account"), "sess-1")
    # Same id but different actor type is a different participant.
    assert reg.is_holder(_identity(), _principal("x", actor_type="end_user"), "sess-1") is False


def test_read_failure_degrades_to_not_holder() -> None:
    redis = _FakeRedis()
    reg = RedisTakeoverRegistry(redis)
    reg.record(_identity(), _principal("u-1"), "sess-1")
    redis.fail = True  # Redis goes down: safe-closed, never a false grant.
    assert reg.is_holder(_identity(), _principal("u-1"), "sess-1") is False


def test_record_failure_does_not_raise() -> None:
    redis = _FakeRedis()
    redis.fail = True
    reg = RedisTakeoverRegistry(redis)
    reg.record(_identity(), _principal("u-1"), "sess-1")  # must not raise

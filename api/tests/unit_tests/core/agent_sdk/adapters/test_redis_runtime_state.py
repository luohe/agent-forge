import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from redis.exceptions import RedisError

from core.agent_sdk.adapters.redis_runtime_state import (
    APP_RUNTIME_TTL_SECONDS,
    NODE_HEARTBEAT_TTL_SECONDS,
    NODE_RESOURCE_TTL_SECONDS,
    AppRuntimeState,
    NodeResource,
    RedisRuntimeState,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from extensions.redis_names import serialize_redis_name


def _node_resource(node_id: str = "node-a", disk_free_pct: float = 55.5) -> NodeResource:
    return NodeResource(
        node_id=node_id,
        disk_free_pct=disk_free_pct,
        disk_free_gb=120.0,
        cpu_pct=5.0,
        mem_pct=30.0,
        active_apps=2,
        internal_url="http://10.0.0.1:8000",
    )


def _app_runtime(app_id: str = "app-1") -> AppRuntimeState:
    return AppRuntimeState(
        app_id=app_id,
        runtime_url="http://127.0.0.1:9001",
        status="running",
        last_active_at=1723536000,
        storage_bytes=2048,
        model="claude-opus-5",
    )


def test_key_helpers_prefix_via_serialize_redis_name() -> None:
    state = RedisRuntimeState(AsyncMock())

    assert state.node_heartbeat_key("node-a") == serialize_redis_name("agent:node:heartbeat:node-a")
    assert state.node_resource_key("node-a") == serialize_redis_name("agent:node:resource:node-a")
    assert state.app_runtime_key("app-1") == serialize_redis_name("agent:app:runtime:app-1:preview")


def test_app_runtime_keys_are_isolated_by_role() -> None:
    state = RedisRuntimeState(AsyncMock())
    preview = RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)
    published = RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PUBLISHED)

    assert state.app_runtime_key(preview) != state.app_runtime_key(published)
    assert state.app_runtime_key(preview).endswith("agent:app:runtime:app-1:preview")
    assert state.app_runtime_key(published).endswith("agent:app:runtime:app-1:published")


def test_models_forbid_extra_fields() -> None:
    with pytest.raises(ValidationError):
        NodeResource(node_id="n", disk_free_pct=1.0, bogus=1)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        AppRuntimeState(app_id="a", bogus=1)  # type: ignore[call-arg]


def test_record_node_heartbeat_writes_heartbeat_and_resource_with_ttl_and_prefixed_keys() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        resource = _node_resource()

        await state.record_node_heartbeat("node-a", resource)

        setex_by_key = {call.args[0]: call.args for call in redis.setex.await_args_list}
        heartbeat_key = state.node_heartbeat_key("node-a")
        resource_key = state.node_resource_key("node-a")

        assert heartbeat_key in setex_by_key
        assert setex_by_key[heartbeat_key][1] == NODE_HEARTBEAT_TTL_SECONDS

        assert resource_key in setex_by_key
        assert setex_by_key[resource_key][1] == NODE_RESOURCE_TTL_SECONDS
        assert NodeResource.model_validate_json(setex_by_key[resource_key][2]) == resource

        # node is registered in the membership set so get_online_nodes can enumerate it
        redis.sadd.assert_awaited()
        assert redis.sadd.await_args.args[1] == "node-a"

    asyncio.run(run())


def test_get_online_nodes_excludes_expired_and_returns_live_resources() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        redis.smembers.return_value = {b"node-alive", b"node-dead"}

        def exists_side_effect(key: str) -> int:
            return 1 if key == state.node_heartbeat_key("node-alive") else 0

        redis.exists.side_effect = exists_side_effect

        alive = _node_resource(node_id="node-alive", disk_free_pct=42.0)

        def get_side_effect(key: str) -> bytes | None:
            if key == state.node_resource_key("node-alive"):
                return alive.model_dump_json().encode()
            return None

        redis.get.side_effect = get_side_effect

        online = await state.get_online_nodes()

        assert [node.node_id for node in online] == ["node-alive"]
        assert online[0].disk_free_pct == 42.0

    asyncio.run(run())


def test_set_get_clear_app_runtime_round_trip() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        runtime = _app_runtime()

        await state.set_app_runtime("app-1", runtime)

        set_call = redis.setex.await_args
        assert set_call.args[0] == state.app_runtime_key("app-1")
        assert set_call.args[1] == APP_RUNTIME_TTL_SECONDS
        assert AppRuntimeState.model_validate_json(set_call.args[2]) == runtime

        redis.get.return_value = runtime.model_dump_json().encode()
        loaded = await state.get_app_runtime("app-1")
        assert loaded == runtime
        redis.get.assert_awaited_with(state.app_runtime_key("app-1"))

        await state.clear_app_runtime("app-1")
        redis.delete.assert_awaited_with(state.app_runtime_key("app-1"))

    asyncio.run(run())


def test_get_app_runtime_returns_none_when_absent() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        redis.get.return_value = None

        assert await state.get_app_runtime("missing") is None

    asyncio.run(run())


def test_get_online_nodes_returns_empty_on_redis_error() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        redis.smembers.side_effect = RedisError("connection refused")

        assert await state.get_online_nodes() == []

    asyncio.run(run())


def test_get_online_nodes_returns_empty_when_resource_fetch_errors() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        redis.smembers.return_value = {b"node-a"}
        redis.exists.return_value = 1
        redis.get.side_effect = RedisError("connection reset")

        assert await state.get_online_nodes() == []

    asyncio.run(run())


def test_get_app_runtime_returns_none_on_redis_error() -> None:
    async def run() -> None:
        redis = AsyncMock()
        state = RedisRuntimeState(redis)
        redis.get.side_effect = RedisError("connection refused")

        assert await state.get_app_runtime("app-1") is None

    asyncio.run(run())


# --- sync reads for the console stack (agent-node-placement) -----------------


class _SyncRedis:
    """Minimal synchronous Redis client double."""

    def __init__(self, *, exists: int = 1, resource: bytes | None = None) -> None:
        self._exists = exists
        self._resource = resource
        self.exists_calls: list[str] = []

    def exists(self, key):
        self.exists_calls.append(key)
        return self._exists

    def get(self, key):
        return self._resource


def test_heartbeat_alive_sync_true_when_key_present() -> None:
    state = RedisRuntimeState(_SyncRedis(exists=1))
    assert state.heartbeat_alive_sync("node-a") is True


def test_heartbeat_alive_sync_false_when_key_missing() -> None:
    state = RedisRuntimeState(_SyncRedis(exists=0))
    assert state.heartbeat_alive_sync("node-a") is False


def test_heartbeat_alive_sync_fails_closed_on_redis_error() -> None:
    redis = _SyncRedis(exists=1)
    redis.exists = lambda key: (_ for _ in ()).throw(RedisError("down"))
    state = RedisRuntimeState(redis)
    assert state.heartbeat_alive_sync("node-a") is False


def test_heartbeat_alive_sync_rejects_async_client() -> None:
    state = RedisRuntimeState(AsyncMock())
    with pytest.raises(TypeError):
        state.heartbeat_alive_sync("node-a")


def test_get_node_resource_sync_parses_snapshot() -> None:
    resource = _node_resource()
    state = RedisRuntimeState(_SyncRedis(resource=resource.model_dump_json().encode()))
    parsed = state.get_node_resource_sync("node-a")
    assert parsed is not None
    assert parsed.node_id == "node-a"
    assert parsed.disk_free_pct == 55.5


def test_get_node_resource_sync_none_when_absent() -> None:
    state = RedisRuntimeState(_SyncRedis(resource=None))
    assert state.get_node_resource_sync("node-a") is None


def test_get_node_resource_sync_degrades_to_none_on_redis_error() -> None:
    redis = _SyncRedis(resource=b"{}")
    redis.get = lambda key: (_ for _ in ()).throw(RedisError("down"))
    state = RedisRuntimeState(redis)
    assert state.get_node_resource_sync("node-a") is None

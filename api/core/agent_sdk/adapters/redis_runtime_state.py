"""Redis-backed volatile runtime state for nodes and App instances (ADR-5 / G-4).

Data tiering: PostgreSQL owns the low-frequency bindings and durable state
(Task 1 tables); this adapter owns the high-frequency, volatile fields that MUST
NOT touch the PG main tables — node heartbeat/resource water-marks and per-App
runtime state (``runtime_url``/``status``/``last_active_at``/``storage_bytes``/
``model``/disk/cpu/mem/…). Every write carries a TTL so a node that stops
heartbeating simply ages out ("待重新心跳" degradation) instead of leaving stale
authoritative rows behind.

Boundary rules (brief hard constraints):
- Redis client is dependency-injected (``__init__(self, redis)``). Runtime-node
  methods use an async client; cleanup also accepts the control plane's sync
  client through an explicit awaitable boundary. This module never imports the
  global ``redis_client``.
- Physical key names always go through ``extensions.redis_names.serialize_redis_name``
  so the configured ``REDIS_KEY_PREFIX`` is applied consistently — no hand-rolled
  prefixing.
- No ``claude_agent_sdk`` / ``docker`` imports here.
- Reads degrade to empty (``[]`` / ``None``) on Redis failure and never raise.
"""

from __future__ import annotations

import inspect
import json
import logging
import time
from collections.abc import Awaitable
from typing import Any

from pydantic import BaseModel, ConfigDict
from redis.exceptions import RedisError

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from extensions.redis_names import serialize_redis_name

logger = logging.getLogger(__name__)


async def _await_if_needed[T](value: T | Awaitable[T]) -> T:
    """Bridge injected sync and async Redis clients without dropping coroutines."""
    if inspect.isawaitable(value):
        return await value
    return value


# TTL for a node heartbeat. Nodes beat on a ~10s period; a 30s TTL means three
# consecutive missed beats (~30s) age the key out and the node drops offline,
# matching the architecture's "连续 3 次丢失约 30 秒判不可用" liveness rule.
NODE_HEARTBEAT_TTL_SECONDS = 30

# The resource snapshot is written alongside each heartbeat and shares its
# liveness window, so it expires on the same 30s schedule.
NODE_RESOURCE_TTL_SECONDS = 30

# App runtime state is refreshed by the node while the instance is active
# (on interaction and on periodic sync). A 300s (5min) window tolerates short
# idle gaps yet still expires once the node stops republishing, so a dead node's
# App instances do not appear runnable forever.
APP_RUNTIME_TTL_SECONDS = 300

# Node wipe-in-progress status: the write is refreshed as dirs are removed, so a
# 120s TTL is the crash breakdown; if the node dies mid-wipe, the bind gate lifts
# once the key ages out instead of sticking forever.
_NODE_WIPE_TTL_SECONDS = 120

# Logical name of the set tracking known node ids, so ``get_online_nodes`` can
# enumerate candidates and then filter by heartbeat liveness.
_NODE_MEMBERSHIP_NAME = "agent:node:members"


def app_runtime_key(key: RuntimeInstanceKey) -> str:
    """Return the single physical Redis key shape for an App runtime role."""
    return serialize_redis_name(f"agent:app:runtime:{key.app_id}:{key.role.value}")


class NodeResource(BaseModel):
    """A node's resource water-mark snapshot, written with each heartbeat."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    disk_free_pct: float
    disk_free_gb: float = 0.0
    cpu_pct: float = 0.0
    mem_pct: float = 0.0
    active_apps: int = 0
    internal_url: str | None = None


class AppRuntimeState(BaseModel):
    """Volatile runtime state for one App instance (Redis-only, never PG main tables)."""

    model_config = ConfigDict(extra="forbid")

    app_id: str
    runtime_url: str | None = None
    status: str | None = None
    last_active_at: int | None = None
    storage_bytes: int | None = None
    model: str | None = None


class RedisRuntimeState:
    """Redis store for node heartbeat/resource and App runtime volatile state.

    All writes are TTL-bounded; all reads degrade to empty values on Redis
    failure instead of propagating the error upward.
    """

    def __init__(self, redis) -> None:
        self._redis = redis

    def node_heartbeat_key(self, node_id: str) -> str:
        return serialize_redis_name(f"agent:node:heartbeat:{node_id}")

    def node_resource_key(self, node_id: str) -> str:
        return serialize_redis_name(f"agent:node:resource:{node_id}")

    def app_runtime_key(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> str:
        key = app_id if isinstance(app_id, RuntimeInstanceKey) else RuntimeInstanceKey(app_id=app_id, role=runtime_role)
        return app_runtime_key(key)

    def _node_membership_key(self) -> str:
        return serialize_redis_name(_NODE_MEMBERSHIP_NAME)

    def node_wipe_key(self, node_id: str) -> str:
        return serialize_redis_name(f"agent:node:wipe:{node_id}")

    async def set_node_wipe_status(self, node_id: str, status: dict[str, Any]) -> None:
        """Write the node's wipe-in-progress status (TTL-bounded, refreshed per progress).

        The wipe-in-progress fact gates console bind (`running=true` ⇒ bind is refused);
        the key is deleted when the wipe completes (user's choice), TTL only backs up a
        crashed process so the gate lifts eventually.
        """
        try:
            await self._redis.setex(self.node_wipe_key(node_id), _NODE_WIPE_TTL_SECONDS, json.dumps(status))
        except RedisError:
            logger.warning("set_node_wipe_status degraded for node %s", node_id, exc_info=True)

    async def clear_node_wipe_status(self, node_id: str) -> None:
        """Delete the node's wipe-in-progress marker on completion."""
        try:
            await self._redis.delete(self.node_wipe_key(node_id))
        except RedisError:
            logger.warning("clear_node_wipe_status degraded for node %s", node_id, exc_info=True)

    def get_node_wipe_status_sync(self, node_id: str) -> dict[str, Any] | None:
        """Sync read of the node's wipe status for the console (gevent)."""
        try:
            raw = self._redis.get(self.node_wipe_key(node_id))
            if inspect.isawaitable(raw):
                if inspect.iscoroutine(raw):
                    raw.close()
                raise TypeError("get_node_wipe_status_sync requires a synchronous Redis client")
            if raw is None:
                return None
            if isinstance(raw, bytes):
                raw = raw.decode()
            return json.loads(raw)
        except (RedisError, ValueError):
            logger.warning("get_node_wipe_status_sync degraded for node %s", node_id, exc_info=True)
            return None

    async def record_node_heartbeat(self, node_id: str, resource: NodeResource) -> None:
        """Refresh a node's heartbeat and resource snapshot, both TTL-bounded.

        The node id is (idempotently) added to the membership set so
        ``get_online_nodes`` can find it; liveness itself is decided by the
        heartbeat key's TTL, not by set membership.
        """
        await self._redis.setex(
            self.node_heartbeat_key(node_id),
            NODE_HEARTBEAT_TTL_SECONDS,
            str(int(time.time())),
        )
        await self._redis.setex(
            self.node_resource_key(node_id),
            NODE_RESOURCE_TTL_SECONDS,
            resource.model_dump_json(),
        )
        await self._redis.sadd(self._node_membership_key(), node_id)

    async def get_online_nodes(self) -> list[NodeResource]:
        """Return resource snapshots for nodes whose heartbeat has not expired.

        Nodes whose heartbeat key has aged out are skipped and pruned from the
        membership set (self-healing so the set stays bounded). Any Redis error
        degrades the whole call to an empty list — the caller treats it as "no
        node currently reachable, awaiting re-heartbeat".
        """
        try:
            members = await self._redis.smembers(self._node_membership_key())
            online: list[NodeResource] = []
            for raw_member in members:
                node_id = raw_member.decode() if isinstance(raw_member, bytes) else raw_member
                if not await self._redis.exists(self.node_heartbeat_key(node_id)):
                    await self._redis.srem(self._node_membership_key(), node_id)
                    continue
                raw_resource = await self._redis.get(self.node_resource_key(node_id))
                if raw_resource is None:
                    continue
                online.append(NodeResource.model_validate_json(raw_resource))
            return online
        except RedisError:
            logger.warning("get_online_nodes degraded to empty list due to Redis error", exc_info=True)
            return []

    async def set_app_runtime(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime: AppRuntimeState,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> None:
        """Write an App instance's volatile runtime state with a TTL."""
        await self._redis.setex(
            self.app_runtime_key(app_id, runtime_role),
            APP_RUNTIME_TTL_SECONDS,
            runtime.model_dump_json(),
        )

    async def get_app_runtime(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> AppRuntimeState | None:
        """Return the App's runtime state, or ``None`` if absent or on Redis error."""
        try:
            raw_runtime = await self._redis.get(self.app_runtime_key(app_id, runtime_role))
        except RedisError:
            logger.warning("get_app_runtime degraded to None due to Redis error", exc_info=True)
            return None
        if raw_runtime is None:
            return None
        return AppRuntimeState.model_validate_json(raw_runtime)

    async def clear_app_runtime(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> None:
        """Delete one role-scoped App runtime state entry with an async client."""
        await _await_if_needed(self._redis.delete(self.app_runtime_key(app_id, runtime_role)))

    def clear_app_runtime_sync(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> None:
        """Delete one role-scoped entry through the control plane's sync client."""
        result = self._redis.delete(self.app_runtime_key(app_id, runtime_role))
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise TypeError("clear_app_runtime_sync requires a synchronous Redis client")

    # --- sync reads for the console (gevent) stack (agent-node-placement) ---
    # ``heartbeat_alive_sync`` fails closed: any Redis error or missing key means
    # "not selectable", which is what the placement validation needs.

    def heartbeat_alive_sync(self, node_id: str) -> bool:
        """Return True only if the node's heartbeat key is still alive (sync client).

        Degrades to ``False`` on Redis error — a node we cannot confirm alive is
        not selectable for new bindings.
        """
        try:
            result = self._redis.exists(self.node_heartbeat_key(node_id))
            if inspect.isawaitable(result):
                if inspect.iscoroutine(result):
                    result.close()
                raise TypeError("heartbeat_alive_sync requires a synchronous Redis client")
            return bool(result)
        except RedisError:
            logger.warning("heartbeat_alive_sync degraded to False due to Redis error", exc_info=True)
            return False

    def get_online_nodes_sync(self) -> list[NodeResource]:
        """Sync variant of ``get_online_nodes`` for the console (gevent) stack.

        Same liveness rule as the async version: membership-set candidates whose
        heartbeat key has not expired (expired members are pruned from the set).
        Requires a synchronous Redis client (``ext_redis.redis_client``); any
        Redis error degrades to an empty list. Async interface unchanged.
        """
        try:
            members = self._redis.smembers(self._node_membership_key())
            if inspect.isawaitable(members):
                if inspect.iscoroutine(members):
                    members.close()
                raise TypeError("get_online_nodes_sync requires a synchronous Redis client")
            online: list[NodeResource] = []
            for raw_member in members:
                node_id = raw_member.decode() if isinstance(raw_member, bytes) else raw_member
                if not self._redis.exists(self.node_heartbeat_key(node_id)):
                    self._redis.srem(self._node_membership_key(), node_id)
                    continue
                raw_resource = self._redis.get(self.node_resource_key(node_id))
                if raw_resource is None:
                    continue
                online.append(NodeResource.model_validate_json(raw_resource))
            return online
        except RedisError:
            logger.warning("get_online_nodes_sync degraded to empty list due to Redis error", exc_info=True)
            return []

    def get_node_resource_sync(self, node_id: str) -> NodeResource | None:
        """Return the node's resource snapshot via the sync client, or ``None``.

        Degrades to ``None`` on Redis error or when the snapshot has aged out;
        callers treat ``None`` as "no water-mark available".
        """
        try:
            raw_resource = self._redis.get(self.node_resource_key(node_id))
            if inspect.isawaitable(raw_resource):
                if inspect.iscoroutine(raw_resource):
                    raw_resource.close()
                raise TypeError("get_node_resource_sync requires a synchronous Redis client")
            if raw_resource is None:
                return None
            return NodeResource.model_validate_json(raw_resource)
        except RedisError:
            logger.warning("get_node_resource_sync degraded to None due to Redis error", exc_info=True)
            return None

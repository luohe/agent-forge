"""Redis reverse index: ``node_id → live App runtime instances`` (ADR-3).

The reverse direction (which live instances sit on node X) is not shard-friendly
as a SQL query — ``node_id`` is not the tenant shard key, so a scan fans out
across every shard. This SET-based index is maintained write-through by
``AgentAppInstanceService`` (add on entering a live-container status, discard on
leaving) and read by the node-registration sweep, keeping the restart sweep
zero-DB and shard-agnostic.

Degradation contract: the index is a mirror, not an authority. Every write is
best-effort — DB commits never roll back on Redis failure. The sweep falls back
to a DB scan when the index read errors; a silently empty index after data loss
is the accepted ADR-3 degradation (instances wait for rebuild).
"""

from __future__ import annotations

import logging

from redis.exceptions import RedisError

from extensions.redis_names import serialize_redis_name

logger = logging.getLogger(__name__)

_KEY_TEMPLATE = "agent_node_instances:{node_id}"


def _key(node_id: str) -> str:
    return serialize_redis_name(_KEY_TEMPLATE.format(node_id=node_id))


class RedisNodeInstanceIndex:
    """SET-backed reverse index over the control plane's sync Redis client."""

    def __init__(self, redis_client) -> None:
        self._redis = redis_client

    def add(self, node_id: str, instance_id: str) -> None:
        try:
            self._redis.sadd(_key(node_id), instance_id)
        except RedisError:
            logger.warning("node instance index add failed for node %s", node_id, exc_info=True)

    def add_many(self, node_id: str, instance_ids: list[str]) -> None:
        if not instance_ids:
            return
        try:
            self._redis.sadd(_key(node_id), *instance_ids)
        except RedisError:
            logger.warning("node instance index bulk add failed for node %s", node_id, exc_info=True)

    def discard(self, node_id: str, instance_id: str) -> None:
        try:
            self._redis.srem(_key(node_id), instance_id)
        except RedisError:
            logger.warning("node instance index discard failed for node %s", node_id, exc_info=True)

    def discard_many(self, node_id: str, instance_ids: list[str]) -> None:
        if not instance_ids:
            return
        try:
            self._redis.srem(_key(node_id), *instance_ids)
        except RedisError:
            logger.warning("node instance index bulk discard failed for node %s", node_id, exc_info=True)

    def members(self, node_id: str) -> set[str]:
        """Live instance ids for one node. Unlike writes, read failures propagate:

        the sweep must be able to distinguish "index says empty" from "index is
        unreadable" and fall back to a DB scan on the latter.
        """
        raw = self._redis.smembers(_key(node_id))
        return {member.decode("utf-8") if isinstance(member, bytes) else str(member) for member in raw}

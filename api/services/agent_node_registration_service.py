"""Console-owned Agent Node registration (agent-node-logical-binding §2).

The registration direction is reversed: physical nodes report only
``physical_node_id + internal_url``. Binding a physical node to a logical
``nodes`` row is an admin action (agent_node_management_service), never a
side effect of registration, so this service no longer upserts node rows:

- ``resolve_node_binding`` — point query by ``physical_node_id`` (unique
  index); returns the bound logical row or None. No writes, no sweeping.
- ``register_physical_node`` — when the physical node is bound, refresh
  ``internal_url``/``last_seen`` on the logical row and sweep that logical
  node's stale live instances (the restarted physical's startup sweep already
  removed every container, so READY/RUNNING/STOPPED rows are stale). Unbound
  registration writes nothing.
"""

from __future__ import annotations

import logging
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node

logger = logging.getLogger(__name__)

# Statuses that claim a live container. On node restart the startup cleaner has
# already removed every physical container (http_surface startup sweep), so any
# instance still in one of these states is stale.
_LIVE_CONTAINER_STATUSES = (
    AppInstanceStatus.READY,
    AppInstanceStatus.RUNNING,
    AppInstanceStatus.STOPPED,
)


class NodeInstanceIndex(Protocol):
    """Reverse index ``node_id → live instances`` (ADR-3); Redis-backed in prod."""

    def members(self, node_id: str) -> set[str]: ...

    def discard_many(self, node_id: str, instance_ids: list[str]) -> None: ...


def resolve_node_binding(session: Session, *, physical_node_id: str) -> Node | None:
    """Point-query the logical node bound to ``physical_node_id`` (unique index).

    Returns the logical ``Node`` row when bound, else None. Pure read: no row
    creation, no sweeping.
    """
    return session.scalar(select(Node).where(Node.physical_node_id == physical_node_id))


def register_physical_node(
    session: Session,
    *,
    physical_node_id: str,
    internal_url: str,
    index: NodeInstanceIndex | None = None,
) -> tuple[bool, Node | None]:
    """Register a physical node against its bound logical node (one transaction).

    On hit: refresh the logical row's ``internal_url``/``last_seen`` and sweep
    the logical node's stale live instances (physical restart cleared every
    container). On miss: return ``(False, None)`` — no row is created and no
    DB write happens.
    """
    node = resolve_node_binding(session, physical_node_id=physical_node_id)
    if node is None:
        return (False, None)
    node.internal_url = internal_url
    node.last_seen = naive_utc_now()
    # register 响应带全量 self-config, 节点已同步 —— 清掉待重推标记 (A 方案下发)。
    node.config_dirty = False
    _invalidate_stale_instances(session, node_id=node.node_id, index=index)
    return (True, node)


def _invalidate_stale_instances(session: Session, *, node_id: str, index: NodeInstanceIndex | None = None) -> int:
    """Mark this node's provisioned instances UNAVAILABLE after a node restart.

    Reverse-index first (ADR-3): when the index is readable, only its members are
    candidates — no ``node_id`` table scan. An index read error falls back to the
    DB scan (the index is a mirror, never the authority). A healthy but empty
    index means the node has no live instances; sweeping nothing is correct.
    Generation is left untouched — the rebuild bumps it. Returns the affected
    row count for observability.
    """
    member_ids: set[str] | None = None
    if index is not None:
        try:
            member_ids = index.members(node_id)
        except Exception:
            logger.warning("node %s instance index unreadable; falling back to DB scan", node_id, exc_info=True)
            member_ids = None
    if index is not None and member_ids is not None:
        return _sweep_indexed_members(session, node_id=node_id, index=index, member_ids=member_ids)
    result = session.execute(
        update(AgentAppInstance)
        .where(
            AgentAppInstance.node_id == node_id,
            AgentAppInstance.status.in_(_LIVE_CONTAINER_STATUSES),
        )
        .values(status=AppInstanceStatus.UNAVAILABLE)
    )
    count = getattr(result, "rowcount", 0) or 0
    if count:
        logger.info("node %s register: marked %d stale instance(s) unavailable", node_id, count)
    return count


def _sweep_indexed_members(session: Session, *, node_id: str, index: NodeInstanceIndex, member_ids: set[str]) -> int:
    if not member_ids:
        return 0
    # Index membership is a hint; the row's own node/status is still checked so a
    # stale index entry can never poison another node's instance.
    stale_ids = list(
        session.scalars(
            select(AgentAppInstance.id).where(
                AgentAppInstance.id.in_(member_ids),
                AgentAppInstance.node_id == node_id,
                AgentAppInstance.status.in_(_LIVE_CONTAINER_STATUSES),
            )
        )
    )
    if not stale_ids:
        return 0
    session.execute(
        update(AgentAppInstance).where(AgentAppInstance.id.in_(stale_ids)).values(status=AppInstanceStatus.UNAVAILABLE)
    )
    logger.info("node %s register: marked %d stale instance(s) unavailable (indexed)", node_id, len(stale_ids))
    index.discard_many(node_id, stale_ids)
    return len(stale_ids)

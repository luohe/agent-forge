"""Console-owned Agent Node registration (agent-node-db-decouple ADR-1).

The ``nodes`` table has exactly one writer from now on: this service. Node Agents
register over HTTP (``POST /console/api/agent-nodes/register``) instead of writing
the DB directly, so a compromised Node no longer holds control-plane write
credentials.

Registering is two DB writes in one transaction, moved verbatim from the retired
node-side ``PgNodeRegistrar``:

1. upsert the node row as ``ONLINE``;
2. mark this node's READY/RUNNING/STOPPED instances ``UNAVAILABLE`` — the Node's
   startup sweep already removed every physical container, so any row still in a
   live-container state is stale ("DB says serviceable, container is gone").
"""

from __future__ import annotations

import logging
from typing import Protocol

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus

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


def register_node(
    session: Session,
    *,
    node_id: str,
    internal_url: str,
    allowed_tenants: str = "",
    max_apps: int | None = None,
    display_name: str | None = None,
    index: NodeInstanceIndex | None = None,
) -> None:
    """Upsert the node as ONLINE and invalidate its stale live instances (one transaction).

    The placement declaration (agent-node-placement FR-2) travels with each
    registration: absent fields mean "all tenants / unlimited / no display name"
    so an un-upgraded Node keeps today's behavior on re-register.
    """
    _upsert_online(
        session,
        node_id=node_id,
        internal_url=internal_url,
        allowed_tenants=allowed_tenants,
        max_apps=max_apps,
        display_name=display_name,
    )
    _invalidate_stale_instances(session, node_id=node_id, index=index)


def deregister_node(session: Session, *, node_id: str) -> None:
    """Mark the node OFFLINE (best-effort; missing rows are already offline)."""
    node = session.get(Node, node_id)
    if node is not None:
        node.status = NodeStatus.OFFLINE
        session.commit()


def _upsert_online(
    session: Session,
    *,
    node_id: str,
    internal_url: str,
    allowed_tenants: str,
    max_apps: int | None,
    display_name: str | None,
) -> None:
    """Insert or refresh the node row as online (safe to repeat on restart)."""
    node = session.get(Node, node_id)
    if node is not None:
        node.internal_url = internal_url
        node.status = NodeStatus.ONLINE
        node.allowed_tenants = allowed_tenants
        node.max_apps = max_apps
        node.display_name = display_name
        session.flush()
        return
    session.add(
        Node(
            node_id=node_id,
            internal_url=internal_url,
            status=NodeStatus.ONLINE,
            allowed_tenants=allowed_tenants,
            max_apps=max_apps,
            display_name=display_name,
        )
    )
    try:
        session.flush()
    except IntegrityError:
        # Another concurrent register won the insert; refresh instead.
        session.rollback()
        existing = session.get(Node, node_id)
        if existing is not None:
            existing.internal_url = internal_url
            existing.status = NodeStatus.ONLINE
            existing.allowed_tenants = allowed_tenants
            existing.max_apps = max_apps
            existing.display_name = display_name
            session.flush()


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

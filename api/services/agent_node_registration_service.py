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

from sqlalchemy import update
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


def register_node(session: Session, *, node_id: str, internal_url: str) -> None:
    """Upsert the node as ONLINE and invalidate its stale live instances (one transaction)."""
    _upsert_online(session, node_id=node_id, internal_url=internal_url)
    _invalidate_stale_instances(session, node_id=node_id)


def deregister_node(session: Session, *, node_id: str) -> None:
    """Mark the node OFFLINE (best-effort; missing rows are already offline)."""
    node = session.get(Node, node_id)
    if node is not None:
        node.status = NodeStatus.OFFLINE
        session.commit()


def _upsert_online(session: Session, *, node_id: str, internal_url: str) -> None:
    """Insert or refresh the node row as online (safe to repeat on restart)."""
    node = session.get(Node, node_id)
    if node is not None:
        node.internal_url = internal_url
        node.status = NodeStatus.ONLINE
        session.flush()
        return
    session.add(Node(node_id=node_id, internal_url=internal_url, status=NodeStatus.ONLINE))
    try:
        session.flush()
    except IntegrityError:
        # Another concurrent register won the insert; refresh instead.
        session.rollback()
        existing = session.get(Node, node_id)
        if existing is not None:
            existing.internal_url = internal_url
            existing.status = NodeStatus.ONLINE
            session.flush()


def _invalidate_stale_instances(session: Session, *, node_id: str) -> int:
    """Mark this node's provisioned instances UNAVAILABLE after a node restart.

    Generation is left untouched — the rebuild bumps it. Returns the affected
    row count for observability.
    """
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

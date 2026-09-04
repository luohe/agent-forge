"""PgNodeRegistrar (Task 8/9 wiring) — writes node identity to the PG nodes table.

The Node Agent's ``Heartbeat.register()`` is async (it runs on the aiohttp event
loop), but the ``nodes`` table is reached through the synchronous
``session_factory``. So the sync write is offloaded with ``asyncio.to_thread``.
Registering marks the node ``online`` so the control plane's
``PgNodeScheduler`` can pick it.

Adapters layer: may import models + sync SQLAlchemy, never docker/claude_agent_sdk.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus

# Statuses that claim a live container. On node restart the startup cleaner has
# already removed every physical container (http_surface startup sweep), so any
# instance still in one of these states is stale — its DB row points at a
# container that no longer exists.
_LIVE_CONTAINER_STATUSES = (
    AppInstanceStatus.READY,
    AppInstanceStatus.RUNNING,
    AppInstanceStatus.STOPPED,
)


class PgNodeRegistrar:
    """Upserts a node's identity into the ``nodes`` table (idempotent, online)."""

    def __init__(self, *, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def register(self, node_id: str, internal_url: str) -> None:
        await asyncio.to_thread(self._upsert_online, node_id, internal_url)
        await asyncio.to_thread(self._invalidate_stale_instances, node_id)

    async def deregister(self, node_id: str) -> None:
        await asyncio.to_thread(self._mark_offline, node_id)

    def _invalidate_stale_instances(self, node_id: str) -> None:
        """Mark this node's provisioned instances UNAVAILABLE after a restart.

        The node's startup sweep removed every physical container while their DB
        rows still say READY/RUNNING/STOPPED — the "DB says serviceable, container
        is gone" window. Left as-is, the Preview send path would resolve them as
        serviceable and bare-ensure a replacement on the node-level fallback env,
        bypassing per-agent config injection. Marking them UNAVAILABLE closes the
        window: the send path (and detail probe) then routes through the
        provisioning task, which rebuilds the container with the resolved
        per-agent runtime env. Generation is left untouched — the rebuild bumps it.
        """
        with self._session_factory() as session:
            session.execute(
                update(AgentAppInstance)
                .where(
                    AgentAppInstance.node_id == node_id,
                    AgentAppInstance.status.in_(_LIVE_CONTAINER_STATUSES),
                )
                .values(status=AppInstanceStatus.UNAVAILABLE)
            )
            session.commit()

    def _upsert_online(self, node_id: str, internal_url: str) -> None:
        """Insert or refresh the node row as online (safe to repeat on restart)."""
        with self._session_factory() as session:
            node = session.get(Node, node_id)
            if node is not None:
                node.internal_url = internal_url
                node.status = NodeStatus.ONLINE
                session.commit()
                return
            session.add(Node(node_id=node_id, internal_url=internal_url, status=NodeStatus.ONLINE))
            try:
                session.commit()
            except IntegrityError:
                # Another concurrent register won the insert; refresh instead.
                session.rollback()
                existing = session.get(Node, node_id)
                if existing is not None:
                    existing.internal_url = internal_url
                    existing.status = NodeStatus.ONLINE
                    session.commit()

    def _mark_offline(self, node_id: str) -> None:
        with self._session_factory() as session:
            node = session.get(Node, node_id)
            if node is not None:
                node.status = NodeStatus.OFFLINE
                session.commit()

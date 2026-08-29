"""PgNodeRegistrar (Task 8/9 wiring) — writes node identity to the PG nodes table.

The Node Agent's ``Heartbeat.register()`` is async (it runs on the aiohttp event
loop), but the ``nodes`` table is reached through the synchronous
``session_factory``. So the sync write is offloaded with ``asyncio.to_thread``,
mirroring how ``entrypoints/agent_worker.py`` runs sync ORM work from its asyncio
entrypoint. Registering marks the node ``online`` so the control plane's
``PgNodeScheduler`` can pick it.

Adapters layer: may import models + sync SQLAlchemy, never docker/claude_agent_sdk.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.agent_app_instance import Node, NodeStatus


class PgNodeRegistrar:
    """Upserts a node's identity into the ``nodes`` table (idempotent, online)."""

    def __init__(self, *, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    async def register(self, node_id: str, internal_url: str) -> None:
        await asyncio.to_thread(self._upsert_online, node_id, internal_url)

    async def deregister(self, node_id: str) -> None:
        await asyncio.to_thread(self._mark_offline, node_id)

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

"""PgNodeScheduler — legacy fallback node picker for unbound Agent Apps.

Pre-requirement Agent Apps have no ``agent_app_node_bindings`` row (see the
one-time backfill in the agent-node-placement migration). Their first instance
creation falls back to this scheduler; the chosen node is then written back as
the app's binding so the other runtime role lands on the same node. New Agent
Apps are always created with an explicit binding and never reach this path.

The Console API is a gevent sync stack (G-5) and cannot ``await`` the async
``RedisRuntimeState``, so this scheduler reads node liveness from the durable
``nodes`` table (``status == online``) instead of the Redis water-marks. The
trade-off is that the disk protection line (a Redis-only metric) is not
applied — acceptable for the legacy single-node fallback.

The former Redis-backed ``AgentNodeScheduler`` was deleted by
agent-node-placement (ADR-3 decision 5): creation-time selection moved to the
explicit binding, so an automatic water-mark picker is dead code.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from models.agent_app_instance import Node, NodeStatus


class NoAvailableNode(Exception):  # noqa: N818
    """No online node is available to place a new instance on.

    Raised so the control plane maps it to 409; the domain name is asserted by
    name in tests, so the ``Error`` suffix convention is waived (as with the
    other AppInstance* faults).
    """


@dataclass(frozen=True)
class PickedNode:
    """A node choice from the PG nodes table (no Redis water-mark here)."""

    node_id: str
    internal_url: str | None


class PgNodeScheduler:
    """Picks the most recently updated online node from the PG ``nodes`` table."""

    def __init__(self, *, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def pick_node(self) -> PickedNode:
        with self._session_factory() as session:
            node = session.query(Node).filter(Node.status == NodeStatus.ONLINE).order_by(Node.updated_at.desc()).first()
        if node is None:
            raise NoAvailableNode("no online node registered in the nodes table")
        return PickedNode(node_id=node.node_id, internal_url=node.internal_url)

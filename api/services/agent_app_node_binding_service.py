"""App-level node binding (agent-node-placement FR-1/FR-3).

The binding row is the synchronous quota reservation that ``agent_app_instances``
cannot provide: instance rows are inserted asynchronously by the provisioning
task, so the app-creation transaction writes one ``agent_app_node_bindings``
row instead. Both runtime roles (preview/published) then read this binding in
the provisioning path and land on the same node.

Selection conditions (FR-3, post-ADR-2): node row ONLINE, tenant whitelist,
Redis heartbeat alive (30s TTL, fail-closed), disk watermark present and
``disk_free_gb >= AGENT_NODE_DISK_MIN_FREE_GB``, and bound count below
``max_apps`` (NULL = unlimited). The nodes row is locked
``SELECT ... FOR UPDATE`` during validation so concurrent creates on one node
serialize and the count-vs-max_apps comparison cannot overshoot.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from configs import dify_config
from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
from extensions.ext_redis import redis_client
from models.agent_app_instance import AgentAppNodeBinding, Node, NodeStatus, ServiceState

logger = logging.getLogger(__name__)


def disk_min_free_gb() -> float:
    """Disk watermark floor on the AGENT_NODE_APPS_ROOT filesystem (FR-3, ADR-2:
    CPU/memory checks were cut; disk remains the only resource gate). 0 disables
    the guard. Read per call so tests can monkeypatch the config."""
    return dify_config.AGENT_NODE_DISK_MIN_FREE_GB


@dataclass(frozen=True)
class NodePlacementView:
    """One node's placement status as shown in the creation-time selector."""

    node_id: str
    display_name: str
    online: bool
    heartbeat_alive: bool
    remaining_slots: int | None  # None = unlimited; clamped to >= 0
    disk_free_gb: float | None  # None = no Redis watermark readable


class AgentAppNodeBindingService:
    """Placement validation, quota reservation, and binding CRUD."""

    def __init__(self, session: Session, runtime_state: RedisRuntimeState | None = None) -> None:
        self._session = session
        self._runtime_state = runtime_state if runtime_state is not None else RedisRuntimeState(redis_client)

    # --- creation path -------------------------------------------------

    def validate_and_bind(self, *, tenant_id: str, app_id: str, node_id: str) -> AgentAppNodeBinding:
        """Validate the node is selectable for this tenant and reserve one slot.

        Runs inside the caller's transaction (the app-creation transaction), so
        the binding commits atomically with the app row. Raises the
        ``controllers.console.agent.error`` HTTP errors on every rejection.
        """
        from controllers.console.agent.error import (
            AgentNodeNotAvailableHTTPError,
            AgentNodeNotFoundHTTPError,
        )

        node = self._lock_node(node_id)
        if node is None:
            raise AgentNodeNotFoundHTTPError()
        if not self._tenant_visible(node, tenant_id):
            # Not visible to this workspace: hide existence (404, anti-enumeration).
            raise AgentNodeNotFoundHTTPError()
        if node.status != NodeStatus.ONLINE:
            raise AgentNodeNotAvailableHTTPError()
        # FR-4/FR-5 gates (CR F1): the selector filters these, but the explicit
        # node_id creation path is the only real placement entry — a direct API
        # caller bypasses the selector, so the same two deployment gates must be
        # enforced here (mirror of list_visible_nodes' where-clause semantics).
        if node.service_state != ServiceState.SERVING:
            raise AgentNodeNotAvailableHTTPError()
        if not node.deployment_enabled:
            raise AgentNodeNotAvailableHTTPError()
        if not self._runtime_state.heartbeat_alive_sync(node_id):
            raise AgentNodeNotAvailableHTTPError()
        min_free_gb = disk_min_free_gb()
        if min_free_gb > 0:
            resource = self._runtime_state.get_node_resource_sync(node_id)
            if resource is None or resource.disk_free_gb < min_free_gb:
                raise AgentNodeNotAvailableHTTPError()
        if node.max_apps is not None and self._bound_count(node_id) >= node.max_apps:
            raise AgentNodeNotAvailableHTTPError()

        binding = AgentAppNodeBinding(app_id=app_id, tenant_id=tenant_id, node_id=node_id)
        self._session.add(binding)
        self._session.flush()
        return binding

    # --- selector list -------------------------------------------------

    def list_visible_nodes(self, tenant_id: str) -> list[NodePlacementView]:
        """Effective deployable logical nodes visible to this tenant, with live placement status.

        agent-node-logical-binding §6: the selector only returns logical nodes
        that are bound (``physical_node_id`` set), serving (not admin-offlined),
        and deployment-enabled. Unbound / offlined / deployment-disabled nodes
        never reach the placement pool. Tenant visibility, heartbeat, disk
        watermark, and ``remaining_slots`` semantics are unchanged.
        """
        nodes = self._session.scalars(
            select(Node)
            .where(
                Node.physical_node_id.is_not(None),
                Node.service_state == ServiceState.SERVING,
                Node.deployment_enabled.is_(True),
            )
            .order_by(Node.created_at.asc())
        ).all()
        views: list[NodePlacementView] = []
        for node in nodes:
            if not self._tenant_visible(node, tenant_id):
                continue
            resource = self._runtime_state.get_node_resource_sync(node.node_id)
            views.append(
                NodePlacementView(
                    node_id=node.node_id,
                    display_name=node.display_name or node.node_id,
                    online=node.status == NodeStatus.ONLINE,
                    heartbeat_alive=self._runtime_state.heartbeat_alive_sync(node.node_id),
                    remaining_slots=self.remaining_slots(node),
                    disk_free_gb=resource.disk_free_gb if resource is not None else None,
                )
            )
        return views

    # --- read / delete -------------------------------------------------

    def get_binding(self, app_id: str) -> AgentAppNodeBinding | None:
        return self._session.get(AgentAppNodeBinding, app_id)

    def delete_binding(self, app_id: str) -> bool:
        binding = self.get_binding(app_id)
        if binding is None:
            return False
        self._session.delete(binding)
        self._session.flush()
        return True

    # --- helpers ---------------------------------------------------------

    def _lock_node(self, node_id: str) -> Node | None:
        return self._session.execute(select(Node).where(Node.node_id == node_id).with_for_update()).scalar_one_or_none()

    @staticmethod
    def _tenant_visible(node: Node, tenant_id: str) -> bool:
        allowed = node.allowed_tenants
        return not allowed or tenant_id in {item.strip() for item in allowed.split(",")}

    def _bound_count(self, node_id: str) -> int:
        return (
            self._session.scalar(
                select(func.count()).select_from(AgentAppNodeBinding).where(AgentAppNodeBinding.node_id == node_id)
            )
            or 0
        )

    def remaining_slots(self, node: Node) -> int | None:
        """Slots left on the node; None = unlimited, never negative.

        When ``max_apps`` is shrunk below the live bound count the surplus
        bindings are kept (existing apps keep running) but the surplus does not
        create negative availability.
        """
        if node.max_apps is None:
            return None
        return max(0, node.max_apps - self._bound_count(node.node_id))

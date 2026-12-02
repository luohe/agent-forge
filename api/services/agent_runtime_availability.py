"""Shared runtime availability for Console preview and published Web surfaces."""

from __future__ import annotations

from typing import Literal, TypedDict

from sqlalchemy.orm import Session

from models.agent_app_instance import AgentAppNodeBinding, Node, ServiceState

RuntimeUnavailableReason = Literal["node_maintenance", "app_unbound", "app_not_found"]


class AppRuntimeAvailability(TypedDict):
    available: bool
    reason: RuntimeUnavailableReason | None


def get_app_runtime_availability(session: Session, app_id: str) -> AppRuntimeAvailability:
    """Resolve only the public availability answer for an already-authorized app.

    The caller owns app/agent authorization. This helper deliberately returns no
    node id, address, or other infrastructure detail to either browser surface.
    """
    binding = session.get(AgentAppNodeBinding, app_id)
    if binding is None:
        return {"available": False, "reason": "app_unbound"}
    node = session.get(Node, binding.node_id)
    if node is None:
        return {"available": False, "reason": "app_unbound"}
    if node.physical_node_id is None or node.service_state != ServiceState.SERVING:
        return {"available": False, "reason": "node_maintenance"}
    return {"available": True, "reason": None}

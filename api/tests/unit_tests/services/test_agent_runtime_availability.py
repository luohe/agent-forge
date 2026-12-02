from unittest.mock import Mock

from models.agent_app_instance import AgentAppNodeBinding, Node, ServiceState
from services.agent_runtime_availability import get_app_runtime_availability


def test_detached_logical_node_is_under_maintenance() -> None:
    binding = AgentAppNodeBinding(app_id="app-a", tenant_id="tenant-a", node_id="node-a")
    node = Node(node_id="node-a", physical_node_id=None, service_state=ServiceState.SERVING)
    session = Mock()
    session.get.side_effect = [binding, node]

    assert get_app_runtime_availability(session, "app-a") == {
        "available": False,
        "reason": "node_maintenance",
    }


def test_app_without_logical_node_binding_remains_unbound() -> None:
    session = Mock()
    session.get.return_value = None

    assert get_app_runtime_availability(session, "app-a") == {
        "available": False,
        "reason": "app_unbound",
    }
    session.get.assert_called_once_with(AgentAppNodeBinding, "app-a")

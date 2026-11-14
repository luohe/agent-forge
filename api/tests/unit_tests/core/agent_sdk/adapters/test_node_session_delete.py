"""Node-backed NodeDeletePort adapter tests."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from core.agent_sdk.adapters.node_session_delete import NodeSessionDeletePort
from core.agent_sdk.application.session_management.contracts import DeleteManyResult, SessionScope
from core.agent_sdk.application.session_management.errors import RuntimeUnavailable
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


def _scope() -> SessionScope:
    return SessionScope(tenant_id="t", app_id="app-a", runtime_role=RuntimeRole.PREVIEW)


def _key() -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW)


def _port(gateway: Mock, *, node_id: str | None = "node-1"):
    gateway_factory = Mock(return_value=gateway)
    resolve_node = Mock(return_value=node_id)
    return NodeSessionDeletePort(gateway_factory=gateway_factory, resolve_node=resolve_node), gateway_factory, resolve_node


def test_delete_resolves_node_and_delegates() -> None:
    gateway = Mock()
    gateway.delete.return_value = "deleted"
    port, gateway_factory, resolve_node = _port(gateway)

    assert port.delete(_scope(), "s1") == "deleted"

    resolve_node.assert_called_once_with(_scope())
    gateway_factory.assert_called_once_with("node-1")
    gateway.delete.assert_called_once_with(_key(), "s1")


def test_delete_no_node_raises_runtime_unavailable() -> None:
    gateway = Mock()
    port, gateway_factory, _ = _port(gateway, node_id=None)

    with pytest.raises(RuntimeUnavailable):
        port.delete(_scope(), "s1")

    gateway_factory.assert_not_called()


def test_delete_many_returns_delete_many_result() -> None:
    gateway = Mock()
    gateway.delete_many.return_value = {"deleted": ["s1"], "busy": ["s2"]}
    port, _, _ = _port(gateway)

    result = port.delete_many(_scope(), ["s1", "s2"])

    assert result == DeleteManyResult(deleted=["s1"], busy=["s2"])
    gateway.delete_many.assert_called_once_with(_key(), ["s1", "s2"])

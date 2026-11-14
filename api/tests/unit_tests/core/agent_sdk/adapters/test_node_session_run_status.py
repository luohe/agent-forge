"""Node-backed RunStatusPort adapter tests (best-effort, read-only)."""

from __future__ import annotations

from unittest.mock import Mock

from core.agent_sdk.adapters.node_session_run_status import NodeSessionRunStatusPort
from core.agent_sdk.application.session_management.contracts import RunStatus, SessionScope
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


def _scope() -> SessionScope:
    return SessionScope(tenant_id="t", app_id="app-a", runtime_role=RuntimeRole.PREVIEW)


def _key() -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW)


def _port(gateway: Mock, *, node_id: str | None = "node-1"):
    gateway_factory = Mock(return_value=gateway)
    resolve_node = Mock(return_value=node_id)
    return NodeSessionRunStatusPort(gateway_factory=gateway_factory, resolve_node=resolve_node)


def test_run_statuses_resolves_node_and_delegates() -> None:
    gateway = Mock()
    gateway.run_statuses.return_value = {"s1": RunStatus.RUNNING}
    port = _port(gateway)

    assert port.run_statuses(_scope(), ["s1"]) == {"s1": RunStatus.RUNNING}
    gateway.run_statuses.assert_called_once_with(_key(), ["s1"])


def test_run_statuses_no_node_returns_empty() -> None:
    port = _port(Mock(), node_id=None)
    assert port.run_statuses(_scope(), ["s1"]) == {}


def test_run_statuses_gateway_error_returns_empty() -> None:
    gateway = Mock()
    gateway.run_statuses.side_effect = RuntimeError("boom")
    port = _port(gateway)
    assert port.run_statuses(_scope(), ["s1"]) == {}

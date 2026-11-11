from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from controllers.console.agent.error import AgentNodeRequiredHTTPError
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource
from models.agent_app_instance import AgentAppNodeBinding
from models.model import AppMode
from services.app_service import AppService, CreateAppParams


def _disable_create_app_external_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("services.app_service.app_was_created.send", Mock())
    monkeypatch.setattr(
        "services.app_service.enterprise_rbac_service.try_sync_creator_access_policy_member_bindings",
        Mock(),
    )
    monkeypatch.setattr("services.app_service.dify_config.BILLING_ENABLED", False)


def _stub_binding_service(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """The placement service talks to sync Redis; stub it, keep the row write real."""
    binding_service = Mock()
    binding_service.validate_and_bind.side_effect = lambda *, tenant_id, app_id, node_id: AgentAppNodeBinding(
        app_id=app_id, tenant_id=tenant_id, node_id=node_id
    )
    monkeypatch.setattr("services.app_service.AgentAppNodeBindingService", lambda session: binding_service)
    return binding_service


def test_create_agent_app_creates_bound_agent_and_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    binding_service = _stub_binding_service(monkeypatch)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(
        name="Research Agent",
        description="Find things",
        mode="agent",
        icon_type="emoji",
        icon="🤖",
        icon_background="#FFEAD5",
        node_id="node-a",
    )

    app = AppService().create_app("tenant-1", params, account, session=sqlite_session)

    assert app.mode == AppMode.AGENT
    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.tenant_id == "tenant-1"
    assert agent.name == "Research Agent"
    assert agent.scope == AgentScope.ROSTER
    assert agent.source == AgentSource.AGENT_APP
    snapshot = sqlite_session.query(AgentConfigSnapshot).filter_by(agent_id=agent.id).one()
    assert snapshot.version == 1
    assert agent.active_config_snapshot_id == snapshot.id
    binding_service.validate_and_bind.assert_called_once()
    kwargs = binding_service.validate_and_bind.call_args.kwargs
    assert kwargs == {"tenant_id": "tenant-1", "app_id": app.id, "node_id": "node-a"}


def test_create_agent_app_leaves_initial_config_unpublished(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    _stub_binding_service(monkeypatch)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(name="Unconfigured Agent", mode="agent", node_id="node-a")

    app = AppService().create_app("tenant-1", params, account, session=sqlite_session)

    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.active_config_is_published is False
    assert agent.active_config_has_model is False


def test_create_agent_app_without_node_id_rejects(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    binding_service = _stub_binding_service(monkeypatch)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(name="No Node Agent", mode="agent")

    with pytest.raises(AgentNodeRequiredHTTPError) as exc:
        AppService().create_app("tenant-1", params, account, session=sqlite_session)

    assert exc.value.error_code == "agent_node_required"
    binding_service.validate_and_bind.assert_not_called()

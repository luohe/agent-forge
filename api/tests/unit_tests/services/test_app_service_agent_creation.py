from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource
from models.model import AppMode
from services.app_service import AppService, CreateAppParams


def _disable_create_app_external_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("services.app_service.app_was_created.send", Mock())
    monkeypatch.setattr(
        "services.app_service.enterprise_rbac_service.try_sync_creator_access_policy_member_bindings",
        Mock(),
    )
    monkeypatch.setattr(
        "services.app_service.FeatureService.get_system_features",
        Mock(return_value=SimpleNamespace(webapp_auth=SimpleNamespace(enabled=False))),
    )
    monkeypatch.setattr("services.app_service.dify_config.BILLING_ENABLED", False)


def test_create_agent_app_creates_bound_agent_and_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(
        name="Research Agent",
        description="Find things",
        mode="agent",
        icon_type="emoji",
        icon="🤖",
        icon_background="#FFEAD5",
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


def test_create_agent_app_leaves_initial_config_unpublished(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(name="Unconfigured Agent", mode="agent")

    app = AppService().create_app("tenant-1", params, account, session=sqlite_session)

    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.active_config_is_published is False
    assert agent.active_config_has_model is False

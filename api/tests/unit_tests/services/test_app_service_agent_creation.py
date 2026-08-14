from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource
from models.model import App, AppMode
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


def test_create_agent_app_creates_bound_agent_snapshot_and_workspace(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    created_workspaces: list[str] = []

    def fake_ensure_workspace(app_id: str, *, root: Path | None = None) -> Path:
        created_workspaces.append(app_id)
        return Path("/tmp/workspaces") / app_id

    monkeypatch.setattr("services.app_service.ensure_workspace", fake_ensure_workspace)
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
    assert created_workspaces == [app.id]


def test_create_agent_app_leaves_initial_config_unpublished(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    monkeypatch.setattr(
        "services.app_service.ensure_workspace",
        lambda app_id, *, root=None: Path("/tmp/workspaces") / app_id,
    )
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(name="Unconfigured Agent", mode="agent")

    app = AppService().create_app("tenant-1", params, account, session=sqlite_session)

    agent = sqlite_session.query(Agent).filter_by(app_id=app.id).one()
    assert agent.active_config_is_published is False
    assert agent.active_config_has_model is False


def test_create_agent_app_rolls_back_database_when_workspace_creation_fails(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)

    def fail_ensure_workspace(app_id: str, *, root: Path | None = None) -> Path:
        raise OSError("workspace unavailable")

    monkeypatch.setattr("services.app_service.ensure_workspace", fail_ensure_workspace)
    account = Mock(id="account-1", current_tenant_id="tenant-1")
    params = CreateAppParams(name="Broken Agent", mode="agent")

    with pytest.raises(OSError, match="workspace unavailable"):
        AppService().create_app("tenant-1", params, account, session=sqlite_session)

    sqlite_session.rollback()
    assert sqlite_session.query(App).filter_by(tenant_id="tenant-1", name="Broken Agent").count() == 0
    assert sqlite_session.query(Agent).filter_by(tenant_id="tenant-1", name="Broken Agent").count() == 0

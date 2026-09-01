from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from models.agent import Agent
from services import agent_roster_service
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


def _create_agent_app(session: Session, tenant_id: str, name: str, account_id: str = "account-1") -> Agent:
    account = Mock(id=account_id, current_tenant_id=tenant_id)
    params = CreateAppParams(name=name, mode="agent")
    app = AppService().create_app(tenant_id, params, account, session=session)
    return session.query(Agent).filter_by(app_id=app.id).one()


def test_list_returns_only_active_roster_agent_apps_for_tenant(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    _create_agent_app(sqlite_session, "tenant-1", "visible-a")
    _create_agent_app(sqlite_session, "tenant-1", "visible-b")
    _create_agent_app(sqlite_session, "tenant-2", "other-tenant")

    agents, has_more = agent_roster_service.list_roster_agents(
        session=sqlite_session,
        tenant_id="tenant-1",
        limit=30,
        page=1,
        sort_by="last_modified",
        name=None,
        is_created_by_me=False,
        account_id="account-1",
    )

    assert {a.name for a in agents} == {"visible-a", "visible-b"}
    assert has_more is False


def test_list_filters_by_name(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    _create_agent_app(sqlite_session, "tenant-1", "research bot")
    _create_agent_app(sqlite_session, "tenant-1", "billing helper")

    agents, _ = agent_roster_service.list_roster_agents(
        session=sqlite_session,
        tenant_id="tenant-1",
        limit=30,
        page=1,
        sort_by="last_modified",
        name="research",
        is_created_by_me=False,
        account_id="account-1",
    )

    assert [a.name for a in agents] == ["research bot"]


def test_list_paginates_with_has_more(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    for i in range(3):
        _create_agent_app(sqlite_session, "tenant-1", f"agent-{i}")

    page1, has_more = agent_roster_service.list_roster_agents(
        session=sqlite_session,
        tenant_id="tenant-1",
        limit=2,
        page=1,
        sort_by="last_modified",
        name=None,
        is_created_by_me=False,
        account_id="account-1",
    )

    assert len(page1) == 2
    assert has_more is True


def test_get_roster_agent_returns_agent_for_owning_tenant(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    found = agent_roster_service.get_roster_agent(session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id)

    assert found is not None
    assert found.id == agent.id


def test_get_roster_agent_cross_tenant_returns_none(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    assert (
        agent_roster_service.get_roster_agent(session=sqlite_session, tenant_id="tenant-2", agent_id=agent.id) is None
    )


def test_resolve_runtime_app_returns_bound_agent_app(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    app = agent_roster_service.resolve_runtime_app(session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id)

    assert app is not None
    assert app.id == agent.app_id


def _ready_soul() -> dict:
    return {
        "model": {
            "plugin_id": "langgenius/anthropic",
            "model_provider": "anthropic",
            "model": "claude-sonnet-5",
        },
        "prompt": {"system_prompt": "You are helpful."},
    }


def test_save_composer_creates_and_activates_snapshot(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(),
    )

    assert result["version"] == 2
    assert result["runtime_ready"] is True
    assert result["created"] is True  # a new version was activated → caller rebuilds the container
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == result["snapshot_id"]
    assert agent.active_config_has_model is True


def test_save_composer_rejects_missing_model(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    with pytest.raises(agent_roster_service.AgentConfigNotReadyError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul={"prompt": {"system_prompt": "hi"}},
        )


def test_save_composer_rejects_blank_prompt(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    soul = _ready_soul()
    soul["prompt"]["system_prompt"] = "   "

    with pytest.raises(agent_roster_service.AgentConfigNotReadyError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


def test_save_composer_noop_when_identical(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    soul = _ready_soul()

    first = agent_roster_service.save_composer(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1", soul=soul
    )
    second = agent_roster_service.save_composer(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1", soul=soul
    )

    assert second["snapshot_id"] == first["snapshot_id"]
    assert second["version"] == first["version"]
    assert second["created"] is False  # identical config → no new version → caller must NOT rebuild


def test_get_composer_reports_runtime_ready_after_save(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    before = agent_roster_service.get_composer(session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id)
    assert before["runtime_ready"] is False

    agent_roster_service.save_composer(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1", soul=_ready_soul()
    )
    after = agent_roster_service.get_composer(session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id)
    assert after["runtime_ready"] is True
    assert after["agent_soul"]["prompt"]["system_prompt"] == "You are helpful."


def test_save_composer_cross_tenant_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-2",
            agent_id=agent.id,
            account_id="account-1",
            soul=_ready_soul(),
        )


def test_save_composer_missing_agent_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id="00000000-0000-0000-0000-000000000001",
            account_id="account-1",
            soul=_ready_soul(),
        )


def test_save_composer_missing_agent_checked_before_soul_validation(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    # An unreachable agent combined with an invalid soul must still surface as
    # not-found (404), never as a config-not-ready (422) error.
    _disable_create_app_external_side_effects(monkeypatch)

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id="00000000-0000-0000-0000-000000000001",
            account_id="account-1",
            soul={"prompt": {"system_prompt": "hi"}},
        )

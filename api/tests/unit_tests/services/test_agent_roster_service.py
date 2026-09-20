import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.sql_runtime_model import CurrentRuntimeModelResolver
from core.agent_sdk.node.model_proxy.contracts import RuntimePhysicalIdentity
from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_PROVIDER_CAPABILITIES, CredentialScope
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import Agent, AgentConfigSnapshot
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from models.agent_config_entities import AgentSoulConfig
from models.enums import PermissionEnum
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential, ProviderType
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


def _add_provider_credential(session: Session, *, tenant_id: str = "tenant-1", provider: str = "anthropic") -> str:
    credential = ProviderCredential(
        tenant_id=tenant_id,
        provider_name=provider,
        credential_name="primary",
        encrypted_config="{}",
        user_id=None,
        visibility=PermissionEnum.ALL_TEAM,
    )
    session.add(credential)
    session.flush()
    return credential.id


def _ready_soul(credential_id: str = "credential-1") -> dict:
    return {
        "model": {
            "plugin_id": "langgenius/anthropic",
            "model_provider": "anthropic",
            "model": "claude-sonnet-5",
            "credential_ref": {"type": "provider", "id": credential_id, "provider": "anthropic"},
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
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )

    assert result["version"] == 2
    assert result["runtime_ready"] is True
    assert result["created"] is True  # a new version was activated → caller rebuilds the container
    snapshot = sqlite_session.get(AgentConfigSnapshot, result["snapshot_id"])
    assert snapshot.config_snapshot.model.model_provider == "langgenius/anthropic/anthropic"
    assert snapshot.config_snapshot.model.plugin_id == "langgenius/anthropic"
    assert snapshot.config_snapshot.model.credential_ref.provider == "langgenius/anthropic/anthropic"
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == result["snapshot_id"]
    assert agent.active_config_has_model is True


def test_switching_only_credential_ref_creates_new_real_snapshot_and_publish_revalidates(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "credential switch")
    first_credential = _add_provider_credential(sqlite_session)
    second_credential = _add_provider_credential(sqlite_session)

    first = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(first_credential),
    )
    switched = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(second_credential),
    )

    assert switched["created"] is True
    assert switched["snapshot_id"] != first["snapshot_id"]
    snapshot = sqlite_session.get(AgentConfigSnapshot, switched["snapshot_id"])
    assert snapshot.config_snapshot.model.credential_ref.id == second_credential

    published = agent_roster_service.publish_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
    )
    assert published["snapshot_id"] == switched["snapshot_id"]


def test_credential_ref_switch_flows_through_real_snapshot_and_runtime_resolver(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "credential switch runtime")
    old_credential = _add_provider_credential(sqlite_session)
    new_credential = _add_provider_credential(sqlite_session)
    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(old_credential),
    )
    switched = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(new_credential),
    )
    snapshot = sqlite_session.get(AgentConfigSnapshot, switched["snapshot_id"])
    node = Node(node_id="node-switch", status=NodeStatus.ONLINE)
    instance = AgentAppInstance(
        tenant_id="tenant-1",
        app_id=agent.app_id,
        runtime_role=RuntimeRole.PREVIEW.value,
        node_id=node.node_id,
        status=AppInstanceStatus.RUNNING,
        generation=2,
        local_data_path="/data/switch",
        applied_config_source_kind="active_snapshot",
        applied_config_source_id=snapshot.id,
        applied_config_fingerprint=config_fingerprint(snapshot.config_snapshot_dict),
    )
    sqlite_session.add_all([node, instance])
    sqlite_session.commit()

    resolved = asyncio.run(
        CurrentRuntimeModelResolver(session_factory=sqlite_session_factory).resolve(
            RuntimePhysicalIdentity(
                node.node_id,
                agent.app_id,
                RuntimeRole.PREVIEW,
                instance.id,
                instance.generation,
            )
        )
    )

    assert resolved.snapshot_id == switched["snapshot_id"]
    assert resolved.credential_ref == new_credential


def test_save_composer_freezes_current_provider_credential_when_ref_is_omitted(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    credential_id = _add_provider_credential(sqlite_session)
    sqlite_session.add(
        Provider(
            tenant_id="tenant-1",
            provider_name="anthropic",
            provider_type=ProviderType.CUSTOM,
            is_valid=True,
            credential_id=credential_id,
        )
    )
    sqlite_session.flush()
    soul = _ready_soul(credential_id)
    soul["model"].pop("credential_ref")

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    snapshot = sqlite_session.get(agent_roster_service.AgentConfigSnapshot, result["snapshot_id"])
    assert snapshot.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "provider",
        "id": credential_id,
        "provider": "langgenius/anthropic/anthropic",
    }


def test_save_composer_prefers_current_model_credential_when_ref_is_omitted(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    credential = ProviderModelCredential(
        tenant_id="tenant-1",
        provider_name="anthropic",
        model_name="claude-sonnet-5",
        model_type=ModelType.LLM,
        credential_name="model-primary",
        encrypted_config="{}",
    )
    sqlite_session.add(credential)
    sqlite_session.flush()
    sqlite_session.add(
        ProviderModel(
            tenant_id="tenant-1",
            provider_name="anthropic",
            model_name="claude-sonnet-5",
            model_type=ModelType.LLM,
            credential_id=credential.id,
            is_valid=True,
        )
    )
    sqlite_session.flush()
    soul = _ready_soul()
    soul["model"].pop("credential_ref")

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    snapshot = sqlite_session.get(agent_roster_service.AgentConfigSnapshot, result["snapshot_id"])
    assert snapshot.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "model",
        "id": credential.id,
        "provider": "langgenius/anthropic/anthropic",
    }


@pytest.mark.parametrize(
    ("provider", "unsupported_scope"),
    [("azure_openai", "provider"), ("google", "model"), ("deepseek", "model")],
)
def test_save_composer_rejects_explicit_credential_scope_not_supported_by_provider(
    provider: str,
    unsupported_scope: str,
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", provider)
    soul = _ready_soul()
    soul["model"]["model_provider"] = provider
    soul["model"]["credential_ref"] = {
        "type": unsupported_scope,
        "id": "credential-1",
        "provider": provider,
    }

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="unsupported"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


@pytest.mark.parametrize(
    ("provider", "expected_scope"),
    [("azure_openai", "model"), ("google", "provider"), ("deepseek", "provider")],
)
def test_save_composer_auto_freezes_only_provider_supported_scope(
    provider: str,
    expected_scope: str,
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", provider)
    provider_credential_id = _add_provider_credential(sqlite_session, provider=provider)
    model_credential = ProviderModelCredential(
        tenant_id="tenant-1",
        provider_name=provider,
        model_name="claude-sonnet-5",
        model_type=ModelType.LLM,
        credential_name="model-primary",
        encrypted_config="{}",
    )
    sqlite_session.add(model_credential)
    sqlite_session.flush()
    sqlite_session.add_all(
        [
            Provider(
                tenant_id="tenant-1",
                provider_name=provider,
                provider_type=ProviderType.CUSTOM,
                is_valid=True,
                credential_id=provider_credential_id,
            ),
            ProviderModel(
                tenant_id="tenant-1",
                provider_name=provider,
                model_name="claude-sonnet-5",
                model_type=ModelType.LLM,
                credential_id=model_credential.id,
                is_valid=True,
            ),
        ]
    )
    sqlite_session.flush()
    soul = _ready_soul()
    soul["model"]["model_provider"] = provider
    soul["model"].pop("credential_ref")

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    snapshot = sqlite_session.get(AgentConfigSnapshot, result["snapshot_id"])
    assert snapshot.config_snapshot.model.credential_ref.type == expected_scope


def test_save_composer_auto_freeze_fails_when_only_unsupported_scope_is_available(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "azure")
    provider = "azure_openai"
    provider_credential_id = _add_provider_credential(sqlite_session, provider=provider)
    sqlite_session.add(
        Provider(
            tenant_id="tenant-1",
            provider_name=provider,
            provider_type=ProviderType.CUSTOM,
            is_valid=True,
            credential_id=provider_credential_id,
        )
    )
    sqlite_session.flush()
    soul = _ready_soul()
    soul["model"]["model_provider"] = provider
    soul["model"].pop("credential_ref")

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="explicit current"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


def test_save_composer_rejects_explicit_null_credential_ref(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    soul = _ready_soul()
    soul["model"]["credential_ref"] = None

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="credential_ref"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


def test_save_composer_rejects_explicit_model_credential_for_previous_model(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    credential = ProviderModelCredential(
        tenant_id="tenant-1",
        provider_name="anthropic",
        model_name="claude-sonnet-4",
        model_type=ModelType.LLM,
        credential_name="previous-model",
        encrypted_config="{}",
    )
    sqlite_session.add(credential)
    sqlite_session.flush()
    soul = _ready_soul()
    soul["model"]["credential_ref"] = {
        "type": "model",
        "id": credential.id,
        "provider": "langgenius/anthropic/anthropic",
    }

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="tenant/provider/model"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


def test_save_composer_rejects_cross_provider_credential_ref(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    soul = _ready_soul(_add_provider_credential(sqlite_session))
    soul["model"]["credential_ref"]["provider"] = "other/provider"

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="provider"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=soul,
        )


@pytest.mark.parametrize(
    ("provider", "scope"),
    sorted(
        (alias, capability.credential_scopes[0])
        for capability in BUILTIN_PROVIDER_CAPABILITIES
        for alias in capability.aliases
    ),
)
def test_save_composer_accepts_every_builtin_provider_alias_with_supported_scope(
    provider: str, scope: CredentialScope, monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", provider)
    soul = _ready_soul()
    soul["model"]["model_provider"] = provider
    if scope is CredentialScope.MODEL:
        credential = ProviderModelCredential(
            tenant_id="tenant-1",
            provider_name=provider,
            model_name=soul["model"]["model"],
            model_type=ModelType.LLM,
            credential_name="model-primary",
            encrypted_config="{}",
        )
        sqlite_session.add(credential)
        sqlite_session.flush()
        soul["model"]["credential_ref"] = {"type": "model", "id": credential.id, "provider": provider}
    else:
        credential_id = _add_provider_credential(sqlite_session, provider=provider)
        soul["model"]["credential_ref"] = {"type": "provider", "id": credential_id, "provider": provider}

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    assert result["runtime_ready"] is True


def test_save_composer_accepts_dynamic_plugin_provider(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    provider = "vendor/unknown/provider"
    soul = _ready_soul(_add_provider_credential(sqlite_session, provider=provider))
    soul["model"].update(plugin_id="vendor/unknown", model_provider=provider, model="unknown")
    soul["model"]["credential_ref"]["provider"] = provider

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    assert result["runtime_ready"] is True


def test_save_composer_freezes_dynamic_provider_model_pointer(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "dynamic")
    provider = "vendor/dynamic/provider"
    credential = ProviderModelCredential(
        tenant_id="tenant-1",
        provider_name=provider,
        model_name="dynamic-model",
        model_type=ModelType.LLM,
        credential_name="model-primary",
        encrypted_config="{}",
    )
    sqlite_session.add(credential)
    sqlite_session.flush()
    sqlite_session.add(
        ProviderModel(
            tenant_id="tenant-1",
            provider_name=provider,
            model_name="dynamic-model",
            model_type=ModelType.LLM,
            credential_id=credential.id,
            is_valid=True,
        )
    )
    soul = _ready_soul()
    soul["model"].update(plugin_id="vendor/dynamic", model_provider=provider, model="dynamic-model")
    soul["model"].pop("credential_ref")

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    snapshot = sqlite_session.get(AgentConfigSnapshot, result["snapshot_id"])
    ref = snapshot.config_snapshot.model.credential_ref
    assert ref is not None
    assert (ref.type, ref.id, ref.provider) == ("model", credential.id, provider)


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
    soul = _ready_soul(_add_provider_credential(sqlite_session))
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
    soul = _ready_soul(_add_provider_credential(sqlite_session))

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
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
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
            soul=_ready_soul(_add_provider_credential(sqlite_session)),
        )


def test_save_composer_missing_agent_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id="00000000-0000-0000-0000-000000000001",
            account_id="account-1",
            soul=_ready_soul(_add_provider_credential(sqlite_session)),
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


# --- publish_agent: flip the active snapshot into the published state ---------


def _published(session: Session, agent: Agent):
    session.refresh(agent)
    return agent


def test_publish_agent_marks_active_snapshot_published(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    # A saved, runnable agent publishes: the active snapshot becomes the frozen
    # published config (active_config_is_published=True) so the published resolver
    # stops failing closed.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    saved = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )

    result = agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-2"
    )

    assert result["published"] is True
    assert result["created"] is True  # first publish flips the flag false→true
    assert result["snapshot_id"] == saved["snapshot_id"]
    assert result["version"] == saved["version"]
    _published(sqlite_session, agent)
    assert agent.active_config_is_published is True
    assert agent.updated_by == "account-2"


def test_publish_agent_accepts_dynamic_plugin_provider(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    provider = "vendor/unknown/provider"
    credential_id = _add_provider_credential(sqlite_session, provider=provider)
    soul = _ready_soul(credential_id)
    soul["model"].update(plugin_id="vendor/unknown", model_provider=provider, model="unknown")
    soul["model"]["credential_ref"]["provider"] = provider
    snapshot = agent_roster_service.AgentConfigSnapshot(
        tenant_id="tenant-1",
        agent_id=agent.id,
        version=2,
        config_snapshot=agent_roster_service.AgentSoulConfig.model_validate(soul),
        created_by="account-1",
    )
    sqlite_session.add(snapshot)
    sqlite_session.flush()
    agent.active_config_snapshot_id = snapshot.id
    agent.active_config_has_model = True
    sqlite_session.commit()

    result = agent_roster_service.publish_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
    )

    assert result["published"] is True


def test_publish_agent_rejects_credential_scope_not_supported_by_provider(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "azure")
    soul = _ready_soul()
    soul["model"]["model_provider"] = "azure_openai"
    soul["model"]["credential_ref"] = {
        "type": "provider",
        "id": _add_provider_credential(sqlite_session, provider="azure_openai"),
        "provider": "azure_openai",
    }
    snapshot = AgentConfigSnapshot(
        tenant_id="tenant-1",
        agent_id=agent.id,
        version=2,
        config_snapshot=AgentSoulConfig.model_validate(soul),
        created_by="account-1",
    )
    sqlite_session.add(snapshot)
    sqlite_session.flush()
    agent.active_config_snapshot_id = snapshot.id
    agent.active_config_has_model = True
    sqlite_session.commit()

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="unsupported"):
        agent_roster_service.publish_agent(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
        )


def test_publish_agent_rejects_when_no_active_snapshot(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    # A brand-new agent has no active snapshot yet — nothing to publish. Must fail
    # closed (not-ready) rather than mark an empty config as published.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    with pytest.raises(agent_roster_service.AgentConfigNotReadyError):
        agent_roster_service.publish_agent(
            session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
        )
    _published(sqlite_session, agent)
    assert agent.active_config_is_published is False


def test_publish_agent_rejects_when_no_runnable_model(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    # An active snapshot without a runnable model must not publish: the published
    # container would have nothing to run. active_config_has_model gates it.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    # Simulate a snapshot present but has_model false (composer never activated a model).
    agent.active_config_snapshot_id = "00000000-0000-0000-0000-0000000000aa"
    agent.active_config_has_model = False
    sqlite_session.commit()

    with pytest.raises(agent_roster_service.AgentConfigNotReadyError):
        agent_roster_service.publish_agent(
            session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
        )


def test_publish_agent_is_idempotent_when_already_published(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    # Re-publishing an already-published agent (no config change) is a safe no-op:
    # the flag stays True and created=False so the caller can tell it was already
    # published. Rebuild safety is handled by the caller + C6, not by suppressing here.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )
    first = agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
    )
    second = agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
    )

    assert first["created"] is True
    assert second["created"] is False
    assert second["published"] is True
    _published(sqlite_session, agent)
    assert agent.active_config_is_published is True


def test_publish_agent_reports_new_snapshot_after_reconfigure(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    # Publish, then change the config (new snapshot), then publish again. The
    # second publish must report the NEW active snapshot/version — the caller uses
    # this + always-rebuild so the published container picks up the new config.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )
    agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
    )
    changed = _ready_soul(_add_provider_credential(sqlite_session))
    changed["prompt"]["system_prompt"] = "You are a specialist."
    resaved = agent_roster_service.save_composer(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1", soul=changed
    )

    republished = agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
    )

    assert republished["snapshot_id"] == resaved["snapshot_id"]
    assert republished["version"] == resaved["version"]
    assert republished["published"] is True


def test_publish_agent_cross_tenant_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.publish_agent(
            session=sqlite_session, tenant_id="tenant-2", agent_id=agent.id, account_id="account-1"
        )


def test_publish_agent_missing_agent_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.publish_agent(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id="00000000-0000-0000-0000-000000000001",
            account_id="account-1",
        )

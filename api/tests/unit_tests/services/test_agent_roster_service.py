from datetime import datetime
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_PROVIDER_CAPABILITIES, CredentialScope
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import Agent, AgentConfigDraft, AgentConfigDraftType, AgentConfigSnapshot
from models.enums import PermissionEnum
from models.model import App
from models.model_config import ModelConfig
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential, ProviderType
from services import agent_roster_service
from services.app_service import AppService, CreateAppParams

_ANTHROPIC_PROVIDER = "langgenius/anthropic/anthropic"


def _disable_create_app_external_side_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("services.app_service.app_was_created.send", Mock())
    monkeypatch.setattr(
        "services.app_service.enterprise_rbac_service.try_sync_creator_access_policy_member_bindings",
        Mock(),
    )
    monkeypatch.setattr("services.app_service.dify_config.BILLING_ENABLED", False)
    # agent-node-placement: app creation binds to an explicit node; stub the
    # reservation so these tests exercise the roster service, not placement.
    binding_service = Mock()
    monkeypatch.setattr(
        "services.app_service.AgentAppNodeBindingService", lambda session: binding_service
    )


def _create_agent_app(session: Session, tenant_id: str, name: str, account_id: str = "account-1") -> Agent:
    account = Mock(id=account_id, current_tenant_id=tenant_id)
    params = CreateAppParams(name=name, mode="agent", node_id="node-a")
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


def test_list_honors_created_time_sort(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    older = _create_agent_app(sqlite_session, "tenant-1", "older")
    newer = _create_agent_app(sqlite_session, "tenant-1", "newer")
    older.created_at = datetime(2026, 1, 1)
    older.updated_at = datetime(2026, 8, 1)
    newer.created_at = datetime(2026, 6, 1)
    newer.updated_at = datetime(2026, 2, 1)
    sqlite_session.commit()

    kwargs = {
        "session": sqlite_session,
        "tenant_id": "tenant-1",
        "limit": 30,
        "page": 1,
        "name": None,
        "is_created_by_me": False,
        "account_id": "account-1",
    }
    modified, _ = agent_roster_service.list_roster_agents(**kwargs, sort_by="last_modified")
    recent, _ = agent_roster_service.list_roster_agents(**kwargs, sort_by="recently_created")
    earliest, _ = agent_roster_service.list_roster_agents(**kwargs, sort_by="earliest_created")

    assert [agent.name for agent in modified] == ["older", "newer"]
    assert [agent.name for agent in recent] == ["newer", "older"]
    assert [agent.name for agent in earliest] == ["older", "newer"]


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


def _add_provider_credential(
    session: Session, *, tenant_id: str = "tenant-1", provider: str = _ANTHROPIC_PROVIDER
) -> str:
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


def _shared_draft(session: Session, agent: Agent) -> AgentConfigDraft:
    draft = session.scalar(
        select(AgentConfigDraft).where(
            AgentConfigDraft.agent_id == agent.id,
            AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT,
            AgentConfigDraft.draft_owner_key == "",
        )
    )
    assert draft is not None
    return draft


def _ready_soul(credential_id: str = "credential-1") -> dict:
    return {
        "model": {
            "plugin_id": "langgenius/anthropic",
            "model_provider": _ANTHROPIC_PROVIDER,
            "model": "claude-sonnet-5",
            "credential_ref": {"type": "provider", "id": credential_id, "provider": _ANTHROPIC_PROVIDER},
        },
        "prompt": {"system_prompt": "You are helpful."},
    }


def test_save_composer_writes_draft_without_publishing(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    published_snapshot_id = agent.active_config_snapshot_id

    result = agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_ready_soul(_add_provider_credential(sqlite_session)),
    )

    assert result["runtime_ready"] is True
    assert result["created"] is True
    assert result["snapshot_id"] == published_snapshot_id
    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot.model.model_provider == "langgenius/anthropic/anthropic"
    assert draft.config_snapshot.model.plugin_id == "langgenius/anthropic"
    assert draft.config_snapshot.model.credential_ref.provider == "langgenius/anthropic/anthropic"
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == published_snapshot_id
    assert agent.active_config_has_model is False
    assert agent.active_config_is_published is False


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
    assert switched["snapshot_id"] == first["snapshot_id"]
    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot.model.credential_ref.id == second_credential
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == first["snapshot_id"]

    published = agent_roster_service.publish_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
    )
    assert published["snapshot_id"] != switched["snapshot_id"]
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == published["snapshot_id"]
    assert agent.active_config_has_model is True
    published_snapshot = sqlite_session.get(AgentConfigSnapshot, published["snapshot_id"])
    assert published_snapshot.config_snapshot.model.credential_ref.id == second_credential


def test_save_composer_freezes_current_provider_credential_when_ref_is_omitted(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    credential_id = _add_provider_credential(sqlite_session)
    sqlite_session.add(
        Provider(
            tenant_id="tenant-1",
            provider_name=_ANTHROPIC_PROVIDER,
            provider_type=ProviderType.CUSTOM,
            is_valid=True,
            credential_id=credential_id,
        )
    )
    sqlite_session.flush()
    soul = _ready_soul(credential_id)
    soul["model"].pop("credential_ref")

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "provider",
        "id": credential_id,
        "provider": _ANTHROPIC_PROVIDER,
    }


def test_save_composer_prefers_current_model_credential_when_ref_is_omitted(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")
    credential = ProviderModelCredential(
        tenant_id="tenant-1",
        provider_name=_ANTHROPIC_PROVIDER,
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
            provider_name=_ANTHROPIC_PROVIDER,
            model_name="claude-sonnet-5",
            model_type=ModelType.LLM,
            credential_id=credential.id,
            is_valid=True,
        )
    )
    sqlite_session.flush()
    soul = _ready_soul()
    soul["model"].pop("credential_ref")

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "model",
        "id": credential.id,
        "provider": _ANTHROPIC_PROVIDER,
    }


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
        provider_name=_ANTHROPIC_PROVIDER,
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
        "provider": _ANTHROPIC_PROVIDER,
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
    [
        (alias, scope)
        for capability in BUILTIN_PROVIDER_CAPABILITIES
        for alias in sorted(capability.aliases)
        for scope in (CredentialScope.MODEL, CredentialScope.PROVIDER)
    ],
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

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    draft = _shared_draft(sqlite_session, agent)
    ref = draft.config_snapshot.model.credential_ref
    assert ref is not None
    assert (ref.type, ref.id, ref.provider) == ("model", credential.id, provider)


# ---------------------------------------------------------------------------
# agent-model-config ADR-4：配置库泛型形态（litellm provider + credential_ref.model_config）
# ---------------------------------------------------------------------------


def _add_model_config(
    session: Session,
    *,
    tenant_id: str = "tenant-1",
    name: str = "glm-prod",
    litellm_provider: str = "openai",
    model: str = "GLM-5.2",
    is_active: bool = True,
) -> str:
    row = ModelConfig(
        tenant_id=tenant_id,
        name=name,
        model_type=ModelType.LLM.value,
        litellm_provider=litellm_provider,
        model=model,
        encrypted_config="{}",
        api_base="https://gateway.example/v1",
        is_active=is_active,
    )
    session.add(row)
    session.flush()
    return row.id


def _model_config_soul(ref: dict | None = None, *, model: str = "GLM-5.2") -> dict:
    soul = {
        "model": {
            "plugin_id": None,
            "model_provider": "openai",
            "model": model,
        },
        "prompt": {"system_prompt": "You are helpful."},
    }
    if ref:
        soul["model"]["credential_ref"] = ref
    return soul


def test_save_composer_freezes_model_config_when_unique_active_match(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "litellm agent")
    config_id = _add_model_config(sqlite_session)
    _add_model_config(sqlite_session, name="glm-emb", model="other-model")

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_model_config_soul(),
    )

    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "model_config",
        "id": config_id,
        "provider": "openai",
    }
    # 泛型 provider 无插件归属（ADR-4）：plugin_id 规范化为 None。
    assert draft.config_snapshot.model.plugin_id is None
    assert draft.config_snapshot.model.model_provider == "openai"


def test_save_composer_rejects_ambiguous_model_config_match(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "ambiguous")
    _add_model_config(sqlite_session, name="glm-prod-a")
    _add_model_config(sqlite_session, name="glm-prod-b")

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="multiple active model configs"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=_model_config_soul(),
        )


def test_save_composer_falls_back_to_plugin_pointer_without_model_config_match(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "fallback")
    credential_id = _add_provider_credential(sqlite_session, provider="openai")
    sqlite_session.add(
        Provider(
            tenant_id="tenant-1",
            provider_name="openai",
            provider_type=ProviderType.CUSTOM,
            is_valid=True,
            credential_id=credential_id,
        )
    )
    sqlite_session.flush()

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_model_config_soul(),
    )

    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "provider",
        "id": credential_id,
        "provider": "openai",
    }


def test_save_composer_rejects_freeze_when_no_model_config_and_no_pointer(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "no cred")

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="explicit current"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=_model_config_soul(),
        )


def test_save_composer_accepts_explicit_model_config_ref(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "explicit ref")
    config_id = _add_model_config(sqlite_session)

    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=_model_config_soul({"type": "model_config", "id": config_id, "provider": "openai"}),
    )

    draft = _shared_draft(sqlite_session, agent)
    assert draft.config_snapshot_dict["model"]["credential_ref"] == {
        "type": "model_config",
        "id": config_id,
        "provider": "openai",
    }

    published = agent_roster_service.publish_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
    )
    snapshot = sqlite_session.get(AgentConfigSnapshot, published["snapshot_id"])
    assert snapshot.config_snapshot.model.credential_ref.type == "model_config"
    assert snapshot.config_snapshot.model.credential_ref.id == config_id


@pytest.mark.parametrize(
    "mutate",
    [
        {"is_active": False},
        {"tenant_id": "tenant-2"},
        {"model": "other-model"},
        {"litellm_provider": "anthropic"},
    ],
)
def test_save_composer_rejects_explicit_model_config_ref_not_valid(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, mutate: dict
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "bad ref")
    config_id = _add_model_config(sqlite_session, **mutate)

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="not valid for tenant"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=_model_config_soul({"type": "model_config", "id": config_id, "provider": "openai"}),
        )


def test_save_composer_rejects_explicit_model_config_ref_missing_row(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "missing ref row")

    with pytest.raises(agent_roster_service.ModelCredentialUnavailableError, match="not valid for tenant"):
        agent_roster_service.save_composer(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            account_id="account-1",
            soul=_model_config_soul({"type": "model_config", "id": "no-such-id", "provider": "openai"}),
        )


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
    # Creation must not look published even though an initial snapshot row exists.
    assert agent.last_published_at is None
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
    assert result["created"] is True
    assert result["snapshot_id"] != saved["snapshot_id"]
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == result["snapshot_id"]
    assert agent.active_config_has_model is True
    _published(sqlite_session, agent)
    assert agent.active_config_is_published is True
    # Ever-published signal: NULL until the first publish, then set forever.
    assert agent.last_published_at is not None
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
    agent_roster_service.save_composer(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
        soul=soul,
    )

    result = agent_roster_service.publish_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        account_id="account-1",
    )

    assert result["published"] is True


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
    sqlite_session.refresh(agent)
    assert agent.active_config_is_published is False
    assert agent.active_config_snapshot_id == resaved["snapshot_id"]

    republished = agent_roster_service.publish_agent(
        session=sqlite_session, tenant_id="tenant-1", agent_id=agent.id, account_id="account-1"
    )

    assert republished["snapshot_id"] != resaved["snapshot_id"]
    sqlite_session.refresh(agent)
    assert agent.active_config_snapshot_id == republished["snapshot_id"]
    assert agent.active_config_is_published is True
    republished_snapshot = sqlite_session.get(AgentConfigSnapshot, republished["snapshot_id"])
    assert republished_snapshot.config_snapshot.prompt.system_prompt == "You are a specialist."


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


# --- update_agent: editable identity fields (name/description/role) ----------


def test_update_agent_updates_identity_and_syncs_backing_app(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "old name")

    updated = agent_roster_service.update_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        name="  new name  ",
        description="  A fresh description  ",
        role="  Researcher  ",
        account_id="account-2",
    )

    assert updated.name == "new name"
    assert updated.description == "A fresh description"
    assert updated.role == "Researcher"
    assert updated.updated_by == "account-2"
    # The backing App's name/description stay in sync so web-app share surfaces
    # reflect the rename.
    app = sqlite_session.get(App, agent.app_id)
    assert app.name == "new name"
    assert app.description == "A fresh description"


def test_update_agent_allows_clearing_description_and_role(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session
) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "keep name")

    updated = agent_roster_service.update_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        name="keep name",
        description=None,
        role="",
        account_id="account-1",
    )

    assert updated.description == ""
    assert updated.role == ""


def test_update_agent_rejects_duplicate_name(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    _create_agent_app(sqlite_session, "tenant-1", "taken")
    agent = _create_agent_app(sqlite_session, "tenant-1", "renamable")

    with pytest.raises(agent_roster_service.AgentNameConflictError):
        agent_roster_service.update_agent(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            name="taken",
            description=None,
            role=None,
            account_id="account-1",
        )


def test_update_agent_rejects_blank_name(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    with pytest.raises(agent_roster_service.AgentNameConflictError):
        agent_roster_service.update_agent(
            session=sqlite_session,
            tenant_id="tenant-1",
            agent_id=agent.id,
            name="   ",
            description=None,
            role=None,
            account_id="account-1",
        )


def test_update_agent_keeps_name_when_unchanged(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    # Renaming an agent to its own current name must not trip the uniqueness check.
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "same")

    updated = agent_roster_service.update_agent(
        session=sqlite_session,
        tenant_id="tenant-1",
        agent_id=agent.id,
        name="same",
        description="d",
        role="r",
        account_id="account-1",
    )

    assert updated.name == "same"


def test_update_agent_cross_tenant_raises_not_found(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _disable_create_app_external_side_effects(monkeypatch)
    agent = _create_agent_app(sqlite_session, "tenant-1", "a")

    with pytest.raises(agent_roster_service.RosterAgentNotFoundError):
        agent_roster_service.update_agent(
            session=sqlite_session,
            tenant_id="tenant-2",
            agent_id=agent.id,
            name="b",
            description=None,
            role=None,
            account_id="account-1",
        )

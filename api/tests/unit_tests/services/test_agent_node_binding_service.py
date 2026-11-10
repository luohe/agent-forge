"""Tests for console-owned runtime binding resolution (agent-node-db-decouple).

The rejection matrix mirrors the old 4-table JOIN resolver one-for-one: every
condition the JOIN encoded in its WHERE clause is now an explicit point-query
check (ADR-4), and credential lookup + decrypt moved console-side (ADR-2). The
credential adapter is stubbed so tests never touch real tenant cryptography.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.provider_credentials import ProviderCredentialAdapterRegistry
from core.agent_sdk.node.model_proxy.contracts import ProviderCredential
from core.model_config import encryption as model_config_encryption
from core.model_config.encryption import ModelConfigSecrets
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import Agent, AgentConfigSnapshot, AgentScope, AgentSource, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelConfig, AgentSoulModelCredentialRef
from models.enums import AppStatus
from models.model import App, AppMode
from models.model_config import ModelConfig
from models.provider import ProviderCredential as ProviderCredentialRecord
from models.provider import ProviderModelCredential
from services.agent_node_binding_service import BindingUnavailableError, resolve_binding

TENANT_ID = "00000000-0000-0000-0000-000000000001"
APP_ID = "00000000-0000-0000-0000-000000000002"
AGENT_ID = "00000000-0000-0000-0000-000000000003"
SNAPSHOT_ID = "00000000-0000-0000-0000-000000000004"
INSTANCE_ID = "00000000-0000-0000-0000-000000000005"
CREDENTIAL_ID = "00000000-0000-0000-0000-000000000006"
NODE_ID = "node-a"
PROVIDER = "langgenius/anthropic/anthropic"
MODEL = "claude-sonnet-4"


class _StubAdapter:
    """Registry adapter that hands stored values back without touching crypto."""

    aliases = frozenset({PROVIDER})

    def __init__(self, *, api_base: str | None = None) -> None:
        self._api_base = api_base
        self.seen: list[dict[str, Any]] = []

    def adapt(self, tenant_id: str, values: dict[str, Any], decrypt, *, model: str) -> ProviderCredential:
        self.seen.append({"tenant_id": tenant_id, "values": values, "model": model})
        return ProviderCredential(api_key=values["api_key"], litellm_provider="anthropic", api_base=self._api_base)


def _registry(api_base: str | None = None) -> tuple[ProviderCredentialAdapterRegistry, _StubAdapter]:
    adapter = _StubAdapter(api_base=api_base)
    return ProviderCredentialAdapterRegistry(adapters=(adapter,)), adapter


def _identity(**overrides) -> dict[str, Any]:
    identity = {
        "instance_id": INSTANCE_ID,
        "node_id": NODE_ID,
        "app_id": APP_ID,
        "runtime_role": RuntimeRole.PREVIEW.value,
        "generation": 7,
    }
    identity.update(overrides)
    return identity


def _config(
    *, credential_id: str | None = CREDENTIAL_ID, credential_type: str = "provider", provider: str = PROVIDER
) -> AgentSoulConfig:
    return AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic",
            model_provider=PROVIDER,
            model=MODEL,
            credential_ref=AgentSoulModelCredentialRef(type=credential_type, id=credential_id, provider=provider),
        )
    )


def _persist_owner_chain(
    session: Session, *, role: RuntimeRole = RuntimeRole.PREVIEW, config: AgentSoulConfig | None = None
) -> None:
    if config is None:
        config = _config()
    session.add(
        App(
            id=APP_ID,
            tenant_id=TENANT_ID,
            name="binding app",
            description="",
            mode=AppMode.AGENT,
            status=AppStatus.NORMAL,
            enable_site=True,
            enable_api=True,
        )
    )
    session.add(Node(node_id=NODE_ID, status=NodeStatus.ONLINE))
    session.add(
        Agent(
            id=AGENT_ID,
            tenant_id=TENANT_ID,
            name="binding agent",
            scope=AgentScope.ROSTER,
            source=AgentSource.AGENT_APP,
            app_id=APP_ID,
            active_config_snapshot_id=SNAPSHOT_ID,
            active_config_has_model=True,
            active_config_is_published=role is RuntimeRole.PUBLISHED,
            status=AgentStatus.ACTIVE,
        )
    )
    session.add(
        AgentConfigSnapshot(
            id=SNAPSHOT_ID,
            tenant_id=TENANT_ID,
            agent_id=AGENT_ID,
            version=1,
            config_snapshot=config,
        )
    )
    session.add(
        AgentAppInstance(
            id=INSTANCE_ID,
            tenant_id=TENANT_ID,
            app_id=APP_ID,
            runtime_role=role.value,
            node_id=NODE_ID,
            status=AppInstanceStatus.RUNNING,
            generation=7,
            local_data_path="/data/runtime",
            applied_config_source_kind="active_snapshot",
            applied_config_source_id=SNAPSHOT_ID,
            applied_config_fingerprint=config_fingerprint(config.model_dump(mode="json")),
        )
    )
    session.commit()


def _persist_provider_credential(
    session: Session, *, tenant_id: str = TENANT_ID, payload: Any = None
) -> ProviderCredentialRecord:
    record = ProviderCredentialRecord(
        tenant_id=tenant_id,
        provider_name=PROVIDER,
        credential_name="primary",
        encrypted_config=json.dumps(payload if payload is not None else {"api_key": "encrypted-key"}),
    )
    record.id = CREDENTIAL_ID
    session.add(record)
    session.commit()
    return record


@pytest.mark.parametrize("role", [RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED])
def test_resolve_returns_binding_with_plaintext_credential(sqlite_session: Session, role: RuntimeRole) -> None:
    _persist_owner_chain(sqlite_session, role=role)
    _persist_provider_credential(sqlite_session)
    registry, adapter = _registry()

    binding = resolve_binding(sqlite_session, registry=registry, **_identity(runtime_role=role.value))

    assert binding.tenant_id == TENANT_ID
    assert binding.app_id == APP_ID
    assert binding.agent_id == AGENT_ID
    assert binding.runtime_role is role
    assert binding.instance_id == INSTANCE_ID
    assert binding.generation == 7
    assert binding.snapshot_id == SNAPSHOT_ID
    assert binding.snapshot_fingerprint == config_fingerprint(_config().model_dump(mode="json"))
    assert binding.provider == PROVIDER
    assert binding.model == MODEL
    assert binding.credential_type == "provider"
    assert binding.credential_ref == CREDENTIAL_ID
    assert binding.credential == ProviderCredential(api_key="encrypted-key", litellm_provider="anthropic")
    # The adapter saw exactly the tenant-scoped row and the requested model.
    assert adapter.seen == [{"tenant_id": TENANT_ID, "values": {"api_key": "encrypted-key"}, "model": MODEL}]


def test_resolve_follows_credential_ref_switch_in_applied_snapshot(sqlite_session: Session) -> None:
    """A save_composer credential switch must surface on the NEXT resolve without
    any instance churn — the console re-derives the binding from the desired
    config every call (successor of the retired node-side SQL resolver flow)."""
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    registry, _ = _registry()

    first = resolve_binding(sqlite_session, registry=registry, **_identity())
    assert first.credential_ref == CREDENTIAL_ID
    assert first.credential.api_key == "encrypted-key"

    rotated_id = "00000000-0000-0000-0000-000000000007"
    rotated = ProviderCredentialRecord(
        tenant_id=TENANT_ID,
        provider_name=PROVIDER,
        credential_name="primary",
        encrypted_config=json.dumps({"api_key": "rotated-key"}),
    )
    rotated.id = rotated_id
    sqlite_session.add(rotated)
    rotated_config = _config(credential_id=rotated_id)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = rotated_config
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(rotated_config.model_dump(mode="json"))
    sqlite_session.commit()

    switched = resolve_binding(sqlite_session, registry=registry, **_identity())

    assert switched.credential_ref == rotated_id
    assert switched.credential.api_key == "rotated-key"


@pytest.mark.parametrize(
    ("mutate", "identity_override"),
    [
        (lambda session: setattr(session.get(Node, NODE_ID), "status", NodeStatus.OFFLINE), {}),
        (lambda session: setattr(session.get(App, APP_ID), "mode", AppMode.CHAT), {}),
        (lambda session: setattr(session.get(App, APP_ID), "tenant_id", AGENT_ID), {}),
        (lambda session: setattr(session.get(Agent, AGENT_ID), "status", AgentStatus.ARCHIVED), {}),
        (
            lambda session: setattr(session.get(AgentAppInstance, INSTANCE_ID), "status", AppInstanceStatus.STOPPED),
            {},
        ),
        (lambda session: None, {"generation": 8}),
        (lambda session: None, {"node_id": "node-b"}),
        (lambda session: None, {"app_id": AGENT_ID}),
        (lambda session: None, {"instance_id": AGENT_ID}),
        (lambda session: None, {"runtime_role": "support"}),
        (
            lambda session: setattr(session.get(AgentAppInstance, INSTANCE_ID), "applied_config_fingerprint", "stale"),
            {},
        ),
    ],
)
def test_resolve_rejects_inactive_or_stale_owner_chain(sqlite_session: Session, mutate, identity_override) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    mutate(sqlite_session)
    sqlite_session.commit()
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError):
        resolve_binding(sqlite_session, registry=registry, **_identity(**identity_override))


@pytest.mark.parametrize(
    "credential_ref",
    [
        None,
        AgentSoulModelCredentialRef(type="provider", id=None, provider=PROVIDER),
        AgentSoulModelCredentialRef(type="provider", id=CREDENTIAL_ID, provider="openai"),
    ],
)
def test_resolve_rejects_missing_or_mismatched_credential_ref(
    sqlite_session: Session, credential_ref: AgentSoulModelCredentialRef | None
) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic",
            model_provider=PROVIDER,
            model=MODEL,
            credential_ref=credential_ref,
        )
    )
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(snapshot.config_snapshot.model_dump(mode="json"))
    sqlite_session.commit()
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_unsupported_credential_type(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = _config(credential_type="magic-handle")
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(snapshot.config_snapshot.model_dump(mode="json"))
    sqlite_session.commit()
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError, match="unsupported credential_ref type"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_unregistered_provider(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    registry = ProviderCredentialAdapterRegistry(adapters=())

    with pytest.raises(BindingUnavailableError, match="adapter is not registered"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_cross_tenant_or_missing_credential_row(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session, tenant_id=AGENT_ID)
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError, match="credential reference does not exist"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_invalid_credential_payload(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session, payload=["not", "an", "object"])
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError, match="credential payload must be an object"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_undecryptable_credential(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session, payload={})
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError, match="credential payload cannot be decrypted"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_rejects_unsafe_api_base(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    _persist_provider_credential(sqlite_session)
    registry, _ = _registry(api_base="http://127.0.0.1:9000/v1")

    with pytest.raises(BindingUnavailableError, match="custom model endpoint is unsafe"):
        resolve_binding(sqlite_session, registry=registry, **_identity())


def test_resolve_supports_model_scoped_credentials(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session)
    snapshot = sqlite_session.get(AgentConfigSnapshot, SNAPSHOT_ID)
    snapshot.config_snapshot = _config(credential_type="model")
    instance = sqlite_session.get(AgentAppInstance, INSTANCE_ID)
    instance.applied_config_fingerprint = config_fingerprint(snapshot.config_snapshot.model_dump(mode="json"))
    record = ProviderModelCredential(
        tenant_id=TENANT_ID,
        provider_name=PROVIDER,
        model_name=MODEL,
        model_type=ModelType.LLM,
        credential_name="primary",
        encrypted_config=json.dumps({"api_key": "model-key"}),
    )
    record.id = CREDENTIAL_ID
    sqlite_session.add(record)
    sqlite_session.commit()
    registry, _ = _registry()

    binding = resolve_binding(sqlite_session, registry=registry, **_identity())

    assert binding.credential_type == "model"
    assert binding.credential.api_key == "model-key"


def test_resolve_rejects_published_role_without_runnable_snapshot(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, role=RuntimeRole.PUBLISHED)
    _persist_provider_credential(sqlite_session)
    agent = sqlite_session.get(Agent, AGENT_ID)
    agent.active_config_has_model = False
    sqlite_session.commit()
    registry, _ = _registry()

    with pytest.raises(BindingUnavailableError):
        resolve_binding(sqlite_session, registry=registry, **_identity(runtime_role=RuntimeRole.PUBLISHED.value))


def test_resolve_keeps_published_model_when_draft_flag_is_dirty(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, role=RuntimeRole.PUBLISHED)
    _persist_provider_credential(sqlite_session)
    agent = sqlite_session.get(Agent, AGENT_ID)
    agent.active_config_is_published = False
    sqlite_session.commit()
    registry, _ = _registry()

    binding = resolve_binding(sqlite_session, registry=registry, **_identity(runtime_role=RuntimeRole.PUBLISHED.value))

    assert binding.snapshot_id == SNAPSHOT_ID
    assert binding.credential_ref == CREDENTIAL_ID


# ---------------------------------------------------------------------------
# agent-model-config ADR-2/4：credential_ref.type="model_config" 配置库直接分支
# ---------------------------------------------------------------------------


MODEL_CONFIG_ID = "00000000-0000-0000-0000-000000000007"
LITELLM_PROVIDER = "openai"
CONFIG_MODEL = "GLM-5.2"
OTHER_TENANT = "00000000-0000-0000-0000-000000000099"


@pytest.fixture
def _stub_model_config_crypto(monkeypatch: pytest.MonkeyPatch) -> None:
    def decrypt(_tenant_id: str, blob: str) -> ModelConfigSecrets:
        raw = json.loads(blob)
        return ModelConfigSecrets(
            api_key=raw["api_key"].removeprefix("enc:"),
            extra_headers={k: v.removeprefix("enc:") for k, v in (raw.get("extra_headers") or {}).items()},
        )

    monkeypatch.setattr(model_config_encryption, "decrypt_model_config", decrypt)


def _model_config_soul() -> AgentSoulConfig:
    return AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id=None,
            model_provider=LITELLM_PROVIDER,
            model=CONFIG_MODEL,
            credential_ref=AgentSoulModelCredentialRef(
                type="model_config", id=MODEL_CONFIG_ID, provider=LITELLM_PROVIDER
            ),
        )
    )


def _persist_model_config(
    session: Session,
    *,
    tenant_id: str = TENANT_ID,
    model_type: str = ModelType.LLM.value,
    litellm_provider: str = LITELLM_PROVIDER,
    model: str = CONFIG_MODEL,
    api_base: str | None = "https://gateway.example/v1",
    is_active: bool = True,
) -> ModelConfig:
    row = ModelConfig(
        tenant_id=tenant_id,
        name="glm-prod",
        model_type=model_type,
        litellm_provider=litellm_provider,
        model=model,
        encrypted_config=json.dumps({"api_key": "enc:live-key", "extra_headers": {"APP-Code": "enc:Dify2025"}}),
        api_base=api_base,
        is_active=is_active,
    )
    row.id = MODEL_CONFIG_ID
    session.add(row)
    session.commit()
    return row


@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_branch_decrypts_and_keeps_identity(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())
    row = _persist_model_config(sqlite_session)

    binding = resolve_binding(sqlite_session, **_identity())

    assert binding.credential_type == "model_config"
    assert binding.credential_ref == MODEL_CONFIG_ID
    assert binding.provider == LITELLM_PROVIDER
    assert binding.model == CONFIG_MODEL
    assert binding.credential == ProviderCredential(
        api_key="live-key",
        litellm_provider=row.litellm_provider,
        api_base="https://gateway.example/v1",
        extra_headers={"APP-Code": "Dify2025"},
    )


@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_branch_allows_missing_api_base(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())
    _persist_model_config(sqlite_session, api_base=None)

    binding = resolve_binding(sqlite_session, **_identity())

    assert binding.credential.api_base is None
    assert binding.credential.api_key == "live-key"


@pytest.mark.parametrize(
    "mutate",
    [
        {"is_active": False},
        {"model_type": ModelType.TEXT_EMBEDDING.value},
        {"model": "other-model"},
        {"litellm_provider": "anthropic"},
        {"tenant_id": OTHER_TENANT},
    ],
)
@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_rejects_inconsistent_or_unusable_rows(
    sqlite_session: Session, mutate: dict[str, Any]
) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())
    _persist_model_config(sqlite_session, **mutate)

    with pytest.raises(BindingUnavailableError, match="credential reference does not exist"):
        resolve_binding(sqlite_session, **_identity())


@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_rejects_missing_row(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())

    with pytest.raises(BindingUnavailableError, match="credential reference does not exist"):
        resolve_binding(sqlite_session, **_identity())


@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_rejects_undecryptable_payload(
    sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())
    _persist_model_config(sqlite_session)

    def explode(_tenant_id: str, _blob: str) -> ModelConfigSecrets:
        raise ValueError("rsa failure")

    monkeypatch.setattr(model_config_encryption, "decrypt_model_config", explode)
    with pytest.raises(BindingUnavailableError, match="cannot be decrypted"):
        resolve_binding(sqlite_session, **_identity())


@pytest.mark.usefixtures("_stub_model_config_crypto")
def test_resolve_model_config_rejects_unsafe_api_base(sqlite_session: Session) -> None:
    _persist_owner_chain(sqlite_session, config=_model_config_soul())
    _persist_model_config(sqlite_session, api_base="http://10.0.0.7:11434/v1")

    with pytest.raises(BindingUnavailableError, match="unsafe"):
        resolve_binding(sqlite_session, **_identity())

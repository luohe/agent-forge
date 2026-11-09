"""Console-owned runtime binding resolution (agent-node-db-decouple ADR-2/ADR-4).

The Node model proxy used to run one 4-table JOIN + config fingerprint + credential
decrypt per model request, holding both DB read credentials and every tenant's RSA
private key. From now on the console resolves the owner-chain once per
``(instance_id, generation)`` and delivers the model binding (model + fingerprint +
decrypted plaintext credential) over HTTP; the Node caches it in memory.

Per ADR-4 the owner-chain is **sequential PK point queries, never a JOIN**, so the
same code survives tenant-sharding: ``agent_app_instances(instance_id)`` →
``nodes(node_id)`` (global table) → ``apps``/``agents``/snapshots/credentials
(tenant tables).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.provider_credentials import ProviderCredentialAdapterRegistry
from core.agent_sdk.node.model_proxy.contracts import ProviderCredential
from core.agent_sdk.node.model_proxy.errors import ProviderUnsupportedError
from core.agent_sdk.node.model_proxy.provider_capabilities import canonical_provider
from core.helper import encrypter
from core.helper.ssrf_proxy import validate_outbound_url
from core.model_config import encryption
from core.tools.errors import ToolSSRFError
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import APP_BACKED_AGENT_SOURCES, Agent, AgentScope, AgentStatus
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from models.enums import AppStatus
from models.model import App, AppMode
from models.model_config import ModelConfig
from models.provider import ProviderCredential as ProviderCredentialRecord
from models.provider import ProviderModelCredential

_SERVICEABLE = (AppInstanceStatus.READY, AppInstanceStatus.RUNNING)
_PROVIDER_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})


class BindingUnavailableError(Exception):
    """Owner chain is not current; the Node must fail closed (contract: 404)."""


@dataclass(frozen=True, slots=True)
class RuntimeBinding:
    tenant_id: str
    app_id: str
    agent_id: str
    runtime_role: RuntimeRole
    instance_id: str
    generation: int
    snapshot_id: str
    snapshot_fingerprint: str
    provider: str
    model: str
    credential_type: str
    credential_ref: str
    credential: ProviderCredential


def resolve_binding(
    session: Session,
    *,
    instance_id: str,
    node_id: str,
    app_id: str,
    runtime_role: str,
    generation: int,
    registry: ProviderCredentialAdapterRegistry | None = None,
) -> RuntimeBinding:
    """Resolve the current binding for one physical identity via PK point queries.

    Every self-reported field (node/app/role/generation) is re-checked against the
    trusted DB row; nothing from the caller is trusted (api-tenant-boundary).
    """
    role = _parse_role(runtime_role)
    instance = session.get(AgentAppInstance, instance_id)
    if instance is None:
        raise BindingUnavailableError("instance not found")
    if instance.node_id != node_id:
        raise BindingUnavailableError("node binding mismatch")
    if instance.app_id != app_id:
        raise BindingUnavailableError("app binding mismatch")
    if instance.runtime_role != role or instance.generation != generation:
        raise BindingUnavailableError("runtime generation is stale")
    if instance.status not in _SERVICEABLE:
        raise BindingUnavailableError("instance is not serviceable")

    node = session.get(Node, instance.node_id)
    if node is None or node.status != NodeStatus.ONLINE:
        raise BindingUnavailableError("bound node is not online")

    app = session.get(App, instance.app_id)
    if (
        app is None
        or app.tenant_id != instance.tenant_id
        or app.mode != AppMode.AGENT
        or app.status != AppStatus.NORMAL
    ):
        raise BindingUnavailableError("app is not a healthy agent app")

    agent = session.scalar(
        select(Agent).where(
            Agent.app_id == app.id,
            Agent.tenant_id == app.tenant_id,
            Agent.scope == AgentScope.ROSTER,
            Agent.source.in_(APP_BACKED_AGENT_SOURCES),
            Agent.status == AgentStatus.ACTIVE,
        )
    )
    if agent is None:
        raise BindingUnavailableError("roster agent is not active")

    from services.agent_runtime_resolver import load_desired_config

    desired = load_desired_config(session, tenant_id=instance.tenant_id, agent=agent, runtime_role=role)
    if desired is None:
        raise BindingUnavailableError("no runnable configuration")
    fingerprint = config_fingerprint(desired.config_dict)
    if instance.applied_config_fingerprint != fingerprint:
        raise BindingUnavailableError("runtime configuration is stale")

    model = desired.config.model if desired.config is not None else None
    ref = model.credential_ref if model is not None else None
    if model is None or ref is None or not ref.id or not ref.type:
        raise BindingUnavailableError("active snapshot has no explicit credential_ref")
    provider = canonical_provider(ref.provider or model.model_provider)
    if provider != canonical_provider(model.model_provider):
        raise BindingUnavailableError("credential_ref provider does not match model provider")

    credential = _decrypt_credential(
        session,
        tenant_id=instance.tenant_id,
        provider=provider,
        model=model.model.strip(),
        credential_type=ref.type.strip(),
        credential_ref=ref.id.strip(),
        registry=registry or ProviderCredentialAdapterRegistry(),
    )
    return RuntimeBinding(
        tenant_id=instance.tenant_id,
        app_id=instance.app_id,
        agent_id=agent.id,
        runtime_role=role,
        instance_id=instance.id,
        generation=instance.generation,
        snapshot_id=desired.source_id,
        snapshot_fingerprint=fingerprint,
        provider=provider,
        model=model.model.strip(),
        credential_type=ref.type.strip(),
        credential_ref=ref.id.strip(),
        credential=credential,
    )


def _parse_role(runtime_role: str) -> RuntimeRole:
    try:
        return RuntimeRole(runtime_role)
    except ValueError:
        raise BindingUnavailableError("runtime role is unknown") from None


def _decrypt_credential(
    session: Session,
    *,
    tenant_id: str,
    provider: str,
    model: str,
    credential_type: str,
    credential_ref: str,
    registry: ProviderCredentialAdapterRegistry,
) -> ProviderCredential:
    """Exact tenant/provider/ref lookup + console-side decrypt (Node sheds the RSA key)."""
    if credential_type == "model_config":
        # agent-model-config ADR-2/4：配置库直接分支——PK 点查 model_configs（含
        # tenant/is_active/llm/model/provider 一致性复检），不经插件凭据注册表。
        return _decrypt_model_config_credential(
            session, tenant_id=tenant_id, provider=provider, model=model, credential_ref=credential_ref
        )
    try:
        provider_adapter = registry.get(provider)
    except ProviderUnsupportedError:
        raise BindingUnavailableError("provider credential adapter is not registered") from None
    aliases = provider_adapter.aliases
    if credential_type in _PROVIDER_TYPES:
        statement = select(ProviderCredentialRecord.encrypted_config).where(
            ProviderCredentialRecord.id == credential_ref,
            ProviderCredentialRecord.tenant_id == tenant_id,
            ProviderCredentialRecord.provider_name.in_(aliases),
        )
    elif credential_type in _MODEL_TYPES:
        statement = select(ProviderModelCredential.encrypted_config).where(
            ProviderModelCredential.id == credential_ref,
            ProviderModelCredential.tenant_id == tenant_id,
            ProviderModelCredential.provider_name.in_(aliases),
            ProviderModelCredential.model_name == model,
            ProviderModelCredential.model_type == ModelType.LLM,
        )
    else:
        raise BindingUnavailableError("unsupported credential_ref type")
    encrypted = session.scalar(statement)
    if not encrypted:
        raise BindingUnavailableError("credential reference does not exist for tenant/provider")
    try:
        values = json.loads(encrypted) if isinstance(encrypted, str) else encrypted
    except (TypeError, json.JSONDecodeError):
        raise BindingUnavailableError("credential payload is invalid") from None
    if not isinstance(values, dict):
        raise BindingUnavailableError("credential payload must be an object")

    try:
        credential = provider_adapter.adapt(tenant_id, values, encrypter.decrypt_token, model=model)
    except Exception as error:
        raise BindingUnavailableError("credential payload cannot be decrypted") from error

    if credential.api_base is not None:
        try:
            validate_outbound_url(credential.api_base)
        except ToolSSRFError as error:
            raise BindingUnavailableError("custom model endpoint is unsafe") from error
    return credential


def _decrypt_model_config_credential(
    session: Session,
    *,
    tenant_id: str,
    provider: str,
    model: str,
    credential_ref: str,
) -> ProviderCredential:
    """配置库直接分支（ADR-2/4）：model_configs 行 → 明文 ProviderCredential。

    复检链：tenant 归属 + is_active + model_type=llm + 条目 model/litellm_provider
    与快照固化值一致。任一项不满足一律 BindingUnavailableError（Node fail-closed
    语义不变：禁用条目 → binding 404 → runtime_model_unavailable）。
    """
    row = session.scalar(
        select(ModelConfig).where(
            ModelConfig.id == credential_ref,
            ModelConfig.tenant_id == tenant_id,
        )
    )
    if (
        row is None
        or not row.is_active
        or row.model_type != ModelType.LLM.value
        or row.model != model
        or row.litellm_provider != provider
    ):
        raise BindingUnavailableError("credential reference does not exist for tenant/provider")
    try:
        secrets = encryption.decrypt_model_config(tenant_id, row.encrypted_config)
    except Exception as error:
        raise BindingUnavailableError("credential payload cannot be decrypted") from error
    credential = ProviderCredential(
        api_key=secrets.api_key,
        litellm_provider=row.litellm_provider,
        api_base=row.api_base,
        extra_headers=secrets.extra_headers or None,
    )
    if credential.api_base is not None:
        try:
            validate_outbound_url(credential.api_base)
        except ToolSSRFError as error:
            raise BindingUnavailableError("custom model endpoint is unsafe") from error
    return credential

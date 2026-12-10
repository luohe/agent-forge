"""Agent roster read/detail/binding-resolution for the Console P0 surface.

Scope guard: only workspace-visible, app-backed roster Agents participate.
Workflow-only agents and cross-tenant records are never returned. All access
is bound by the full tenant owner chain; callers never pass an app id in.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.agent_sdk.node.model_proxy.provider_capabilities import (
    CredentialScope,
    canonical_plugin_id,
    canonical_provider,
    provider_capability,
)
from core.model_config.entities import SUPPORTED_LITELLM_PROVIDERS
from core.skill_package.validate_install import validate_install
from graphon.model_runtime.entities.model_entities import ModelType
from libs.datetime_utils import naive_utc_now
from models.agent import (
    APP_BACKED_AGENT_SOURCES,
    Agent,
    AgentConfigDraft,
    AgentConfigDraftType,
    AgentConfigSnapshot,
    AgentScope,
    AgentStatus,
)
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelCredentialRef
from models.model import App, AppMode
from models.model_config import ModelConfig
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential
from services.agent_runtime_resolver import load_shared_draft


class AgentConfigNotReadyError(Exception):
    """Raised when a composer save/lookup cannot produce a runnable config."""


class ModelCredentialUnavailableError(Exception):
    """Raised when the selected credential is absent, incomplete, or mismatched."""


class UnsupportedRuntimeConfigError(Exception):
    """Raised when the submitted soul carries fields outside the P0 whitelist."""


class RosterAgentNotFoundError(Exception):
    """Raised when a composer write targets an agent unreachable for the tenant.

    Distinct from AgentConfigNotReadyError so the controller can map an
    unreachable/cross-tenant agent to 404, matching the read endpoints, instead
    of reporting a 422 "config not ready".
    """


class AgentNameConflictError(Exception):
    """Raised when a rename collides with another active roster agent in the tenant.

    The ``agents`` table carries a ``(tenant_id, roster_unique_name)`` unique
    constraint (roster_unique_name is computed from name for active roster
    agents), so a duplicate name would otherwise surface as an opaque
    IntegrityError on commit.
    """


def _roster_conditions(tenant_id: str) -> list:
    return [
        Agent.tenant_id == tenant_id,
        Agent.scope == AgentScope.ROSTER,
        Agent.source.in_(APP_BACKED_AGENT_SOURCES),
        Agent.status == AgentStatus.ACTIVE,
        Agent.app_id.is_not(None),
    ]


def list_roster_agents(
    *,
    session: Session,
    tenant_id: str,
    limit: int,
    page: int,
    sort_by: str,
    name: str | None,
    is_created_by_me: bool,
    account_id: str,
) -> tuple[list[Agent], bool]:
    """Return one page of roster agents plus a has_more flag."""
    order_by = {
        "last_modified": Agent.updated_at.desc(),
        "recently_created": Agent.created_at.desc(),
        "earliest_created": Agent.created_at.asc(),
    }.get(sort_by)
    if order_by is None:
        raise ValueError(f"unsupported sort_by: {sort_by}")
    conditions = _roster_conditions(tenant_id)
    if name:
        conditions.append(Agent.name.ilike(f"%{name}%"))
    if is_created_by_me:
        conditions.append(Agent.created_by == account_id)

    statement = select(Agent).where(*conditions).order_by(order_by).limit(limit + 1).offset((page - 1) * limit)
    rows = list(session.scalars(statement).all())
    has_more = len(rows) > limit
    return rows[:limit], has_more


def get_roster_agent(*, session: Session, tenant_id: str, agent_id: str) -> Agent | None:
    """Load a roster agent under the tenant owner chain, or None if unreachable."""
    return session.scalars(select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id))).one_or_none()


def get_roster_agent_by_app_id(*, session: Session, tenant_id: str, app_id: str) -> Agent | None:
    """Load the roster agent bound to an Agent App under the tenant owner chain."""
    return session.scalars(select(Agent).where(Agent.app_id == app_id, *_roster_conditions(tenant_id))).one_or_none()


def resolve_runtime_app(*, session: Session, tenant_id: str, agent_id: str) -> App | None:
    """Resolve the Agent App bound to a roster agent, server-side only.

    The binding is derived from ``Agent.app_id`` and re-verified against a
    tenant-scoped ``mode=agent`` App. Callers must never supply an app id.
    """
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None or agent.app_id is None:
        return None
    return session.scalars(
        select(App).where(
            App.id == agent.app_id,
            App.tenant_id == tenant_id,
            App.mode == AppMode.AGENT,
        )
    ).one_or_none()


def update_agent(
    *,
    session: Session,
    tenant_id: str,
    agent_id: str,
    name: str,
    description: str | None,
    role: str | None,
    account_id: str,
) -> Agent:
    """Update a roster agent's name/description/role and sync the backing App.

    The runtime node is intentionally not editable here: it is a deployment-time
    placement decision reserved for the node-placement flow, not a rename of the
    Agent identity. The ``node_id`` lives on the ``agent_app_node_bindings`` row
    and is untouched by this path.

    ``name`` is trimmed server-side and checked against the roster unique-name
    constraint (collisions with other active roster agents raise
    ``AgentNameConflictError``). The backing App's name/description are kept in
    sync so the web-app share surfaces reflect the rename.
    """
    agent = session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id)).with_for_update()
    ).one_or_none()
    if agent is None:
        raise RosterAgentNotFoundError("agent not found")

    new_name = name.strip()
    if not new_name:
        raise AgentNameConflictError("name must not be blank")

    duplicate = session.scalar(
        select(Agent.id).where(
            Agent.tenant_id == tenant_id,
            Agent.scope == AgentScope.ROSTER,
            Agent.status == AgentStatus.ACTIVE,
            Agent.name == new_name,
            Agent.id != agent.id,
        ).limit(1)
    )
    if duplicate is not None:
        raise AgentNameConflictError("agent name already exists")

    new_description = (description or "").strip()
    new_role = (role or "").strip()
    agent.name = new_name
    agent.description = new_description
    agent.role = new_role
    agent.updated_by = account_id

    if agent.app_id:
        app = session.get(App, agent.app_id)
        if app is not None and app.tenant_id == tenant_id:
            app.name = new_name
            app.description = new_description
            app.updated_by = account_id

    session.commit()
    return agent


_PROVIDER_CREDENTIAL_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_CREDENTIAL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})


def _canonicalize_model_identity(config: AgentSoulConfig) -> None:
    model = config.model
    if model is None:
        return
    provider = canonical_provider(model.model_provider)
    if provider in SUPPORTED_LITELLM_PROVIDERS:
        # 配置库泛型形态（ADR-4）：litellm 字符串无插件归属，plugin_id 置 None。
        plugin_id = None
    else:
        try:
            plugin_id = canonical_plugin_id(provider)
        except ValueError as error:
            raise UnsupportedRuntimeConfigError(str(error)) from error
    model.model_provider = provider
    model.plugin_id = plugin_id
    if model.credential_ref is not None:
        ref_provider = canonical_provider(model.credential_ref.provider or "")
        if ref_provider and ref_provider != provider:
            raise ModelCredentialUnavailableError("model credential_ref provider must match model_provider")
        model.credential_ref.provider = provider


def _provider_storage_names(provider: str) -> tuple[str, ...]:
    capability = provider_capability(provider)
    return tuple(capability.aliases) if capability is not None else (provider,)


def _current_credential_pointer(
    *, session: Session, tenant_id: str, provider: str, model: str, scope: CredentialScope
) -> str | None:
    provider_names = _provider_storage_names(provider)
    if scope is CredentialScope.MODEL:
        return session.scalar(
            select(ProviderModel.credential_id).where(
                ProviderModel.tenant_id == tenant_id,
                ProviderModel.provider_name.in_(provider_names),
                ProviderModel.model_name == model,
                ProviderModel.model_type == ModelType.LLM,
                ProviderModel.is_valid.is_(True),
            )
        )
    return session.scalar(
        select(Provider.credential_id).where(
            Provider.tenant_id == tenant_id,
            Provider.provider_name.in_(provider_names),
            Provider.is_valid.is_(True),
        )
    )


def _freeze_current_credential_ref(*, session: Session, tenant_id: str, config: AgentSoulConfig) -> None:
    """Resolve an omitted ref from the current model pointer, then the provider pointer.

    配置库泛型形态（ADR-4）优先：litellm provider 且配置库内 (provider, model) 唯一
    活跃 LLM 条目命中 → 固化 type=model_config；多解报错；零命中回落旧插件凭据指针。
    """
    model = config.model
    if model is None or "credential_ref" in model.model_fields_set:
        return
    provider = model.model_provider.strip()
    if provider in SUPPORTED_LITELLM_PROVIDERS:
        matches = list(
            session.scalars(
                select(ModelConfig.id).where(
                    ModelConfig.tenant_id == tenant_id,
                    ModelConfig.litellm_provider == provider,
                    ModelConfig.model == model.model,
                    ModelConfig.model_type == ModelType.LLM.value,
                    ModelConfig.is_active.is_(True),
                )
            )
        )
        if len(matches) == 1:
            model.credential_ref = AgentSoulModelCredentialRef(
                type="model_config", id=str(matches[0]), provider=provider
            )
            return
        if len(matches) > 1:
            raise ModelCredentialUnavailableError(
                "multiple active model configs match the provider/model; set credential_ref explicitly"
            )
    for scope in (CredentialScope.MODEL, CredentialScope.PROVIDER):
        pointer = _current_credential_pointer(
            session=session, tenant_id=tenant_id, provider=provider, model=model.model, scope=scope
        )
        if pointer:
            model.credential_ref = AgentSoulModelCredentialRef(type=scope.value, id=pointer, provider=provider)
            return
    raise ModelCredentialUnavailableError("an explicit current model credential is required")


def _validate_credential_ref(*, session: Session, tenant_id: str, config: AgentSoulConfig) -> None:
    model = config.model
    if model is None or model.credential_ref is None:
        raise ModelCredentialUnavailableError("an explicit model credential_ref is required")
    ref = model.credential_ref
    provider = (ref.provider or "").strip()
    if not ref.id or not ref.type or not provider:
        raise ModelCredentialUnavailableError("credential_ref type, id, and provider are required")
    if provider != model.model_provider.strip():
        raise ModelCredentialUnavailableError("model credential_ref provider must match model_provider")
    provider_names = _provider_storage_names(provider)
    if ref.type == "model_config":
        # agent-model-config ADR-4：显式引用配置库条目——存在 + 归本租户 + 活跃 +
        # LLM 条目 + 条目 model/provider 与模型选择一致（binding resolve 同源复检）。
        row = session.scalar(
            select(ModelConfig).where(
                ModelConfig.id == ref.id,
                ModelConfig.tenant_id == tenant_id,
            )
        )
        if (
            row is None
            or not row.is_active
            or row.model_type != ModelType.LLM.value
            or row.model != model.model
            or row.litellm_provider != provider
        ):
            raise ModelCredentialUnavailableError("model credential_ref is not valid for tenant/provider/model")
        return
    if ref.type in _PROVIDER_CREDENTIAL_TYPES:
        exists = session.scalar(
            select(ProviderCredential.id).where(
                ProviderCredential.id == ref.id,
                ProviderCredential.tenant_id == tenant_id,
                ProviderCredential.provider_name.in_(provider_names),
            )
        )
    elif ref.type in _MODEL_CREDENTIAL_TYPES:
        exists = session.scalar(
            select(ProviderModelCredential.id).where(
                ProviderModelCredential.id == ref.id,
                ProviderModelCredential.tenant_id == tenant_id,
                ProviderModelCredential.provider_name.in_(provider_names),
                ProviderModelCredential.model_name == model.model,
                ProviderModelCredential.model_type == ModelType.LLM,
            )
        )
    else:
        raise ModelCredentialUnavailableError("unsupported model credential_ref type")
    if exists is None:
        raise ModelCredentialUnavailableError("model credential_ref is not valid for tenant/provider/model")


def _validate_ready_soul(soul: dict) -> AgentSoulConfig:
    """Structurally validate the soul and enforce P0 runtime readiness.

    Structural validation (closed permission_mode literal, no extra fields,
    no plaintext secrets) is delegated to AgentSoulConfig. Readiness adds the
    business rule that a runnable config needs a model and a non-blank prompt.
    """
    try:
        config = AgentSoulConfig.model_validate(soul or {})
    except Exception as exc:  # pydantic ValidationError → typed domain error
        raise UnsupportedRuntimeConfigError(str(exc)) from exc

    if config.model is None or not config.model.model:
        raise AgentConfigNotReadyError("model provider and model are required")
    _canonicalize_model_identity(config)
    credential_ref = config.model.credential_ref
    if credential_ref is not None:
        if not credential_ref.id or not credential_ref.type or not credential_ref.provider:
            raise ModelCredentialUnavailableError("credential_ref type, id, and provider are required")
        if credential_ref.provider != config.model.model_provider:
            raise ModelCredentialUnavailableError("model credential_ref provider must match model_provider")
    if not config.prompt.system_prompt.strip():
        raise AgentConfigNotReadyError("system_prompt must not be empty")
    return config


def _snapshot_for(session: Session, agent: Agent) -> AgentConfigSnapshot | None:
    if not agent.active_config_snapshot_id:
        return None
    snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
    if snapshot is None or snapshot.tenant_id != agent.tenant_id or snapshot.agent_id != agent.id:
        return None
    return snapshot


def _config_dict(config: AgentSoulConfig) -> dict:
    return config.model_dump(mode="json")


def _soul_is_runnable(config: AgentSoulConfig) -> bool:
    return config.model is not None and bool(config.model.model)


def _sync_publish_flag(*, agent: Agent, snapshot: AgentConfigSnapshot | None, draft_dict: dict) -> None:
    """Keep the dirty flag aligned with the draft without moving the published pointer."""
    agent.active_config_is_published = bool(
        agent.active_config_has_model and snapshot is not None and snapshot.config_snapshot_dict == draft_dict
    )


def get_composer(*, session: Session, tenant_id: str, agent_id: str) -> dict | None:
    """Return the shared draft the composer edits, plus the published snapshot pointer."""
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None:
        return None
    snapshot = _snapshot_for(session, agent)
    draft = load_shared_draft(session, tenant_id=tenant_id, agent_id=agent.id)
    if draft is not None:
        soul = draft.config_snapshot_dict
        runnable = _soul_is_runnable(draft.config_snapshot)
    else:
        soul = snapshot.config_snapshot_dict if snapshot else {}
        runnable = _soul_is_runnable(snapshot.config_snapshot) if snapshot is not None else False
    return {
        "agent_soul": soul,
        "active_config_snapshot": ({"id": snapshot.id, "version": snapshot.version} if snapshot else None),
        "active_config_is_published": bool(agent.active_config_snapshot_id and agent.active_config_is_published),
        "draft": ({"id": draft.id, "updated_at": draft.updated_at} if draft is not None else None),
        "runtime_ready": runnable,
    }


def _save_response(agent: Agent, snapshot: AgentConfigSnapshot | None, *, created: bool) -> dict:
    return {
        "snapshot_id": snapshot.id if snapshot is not None else None,
        "version": snapshot.version if snapshot is not None else None,
        "runtime_ready": True,
        "created": created,
    }


def save_composer(
    *,
    session: Session,
    tenant_id: str,
    agent_id: str,
    account_id: str,
    soul: dict,
) -> dict:
    """Validate and store the shared draft. Does not publish it.

    The published pointer and ``active_config_has_model`` stay put. ``created``
    is true when the draft content changed, so the caller rebuilds only the
    preview container.
    """
    # Resource reachability first (404), then content validation (422): an
    # unreachable/cross-tenant agent must not leak through a config error, and a
    # missing agent combined with an invalid soul must still surface as not-found.
    agent = session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id)).with_for_update()
    ).one_or_none()
    if agent is None:
        raise RosterAgentNotFoundError("agent not found")

    config = _validate_ready_soul(soul)
    _freeze_current_credential_ref(session=session, tenant_id=tenant_id, config=config)
    _validate_credential_ref(session=session, tenant_id=tenant_id, config=config)
    validate_install(
        session,
        tenant_id=tenant_id,
        agent_id=agent.id,
        skills=config.config_skills,
    )
    draft_dict = _config_dict(config)
    snapshot = _snapshot_for(session, agent)
    draft = load_shared_draft(session, tenant_id=tenant_id, agent_id=agent.id)
    if draft is not None and draft.config_snapshot_dict == draft_dict:
        return _save_response(agent, snapshot, created=False)

    if draft is None:
        draft = AgentConfigDraft(
            tenant_id=tenant_id,
            agent_id=agent.id,
            draft_type=AgentConfigDraftType.DRAFT,
            account_id=None,
            draft_owner_key="",
            base_snapshot_id=snapshot.id if snapshot is not None else None,
            config_snapshot=config,
            created_by=account_id,
            updated_by=account_id,
        )
        session.add(draft)
    else:
        draft.config_snapshot = config
        draft.updated_by = account_id
    _sync_publish_flag(agent=agent, snapshot=snapshot, draft_dict=draft_dict)
    agent.updated_by = account_id
    session.commit()

    return _save_response(agent, snapshot, created=True)


def _require_publishable(session: Session, *, tenant_id: str, config: AgentSoulConfig) -> None:
    if not _soul_is_runnable(config):
        raise AgentConfigNotReadyError("a runnable configuration is required before publishing")
    model = config.model
    credential_ref = model.credential_ref if model is not None else None
    if credential_ref is None or not credential_ref.id or not credential_ref.type or not credential_ref.provider:
        raise ModelCredentialUnavailableError("active configuration requires a complete model credential_ref")
    _validate_credential_ref(session=session, tenant_id=tenant_id, config=config)


def publish_agent(
    *,
    session: Session,
    tenant_id: str,
    agent_id: str,
    account_id: str,
) -> dict:
    """Freeze the shared draft into a new snapshot and point production at it.

    A draft that already matches the runnable published snapshot does not create
    another version. ``created`` reports whether this call produced a new
    snapshot. The caller still rebuilds the published container; an unchanged
    fingerprint makes that rebuild a no-op.
    """
    agent = session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id)).with_for_update()
    ).one_or_none()
    if agent is None:
        raise RosterAgentNotFoundError("agent not found")

    draft = load_shared_draft(session, tenant_id=tenant_id, agent_id=agent.id)
    current = _snapshot_for(session, agent)
    if draft is not None:
        config = AgentSoulConfig.model_validate(draft.config_snapshot_dict)
    elif current is not None:
        config = current.config_snapshot
    else:
        raise AgentConfigNotReadyError("a runnable configuration is required before publishing")
    validate_install(
        session,
        tenant_id=tenant_id,
        agent_id=agent.id,
        skills=config.config_skills,
    )
    _require_publishable(session, tenant_id=tenant_id, config=config)
    draft_dict = _config_dict(config)

    created = False
    if current is not None and agent.active_config_has_model and current.config_snapshot_dict == draft_dict:
        snapshot = current
    else:
        next_version = (
            session.scalar(
                select(func.max(AgentConfigSnapshot.version)).where(AgentConfigSnapshot.agent_id == agent.id)
            )
            or 0
        ) + 1
        snapshot = AgentConfigSnapshot(
            tenant_id=tenant_id,
            agent_id=agent.id,
            version=next_version,
            config_snapshot=config,
            summary=f"Publish v{next_version}",
            created_by=account_id,
        )
        session.add(snapshot)
        session.flush()
        agent.active_config_snapshot_id = snapshot.id
        created = True
        if draft is not None:
            draft.base_snapshot_id = snapshot.id
            draft.updated_by = account_id

    agent.active_config_has_model = True
    agent.active_config_is_published = True
    agent.last_published_at = naive_utc_now()
    agent.updated_by = account_id

    session.commit()

    return {
        "snapshot_id": snapshot.id,
        "version": snapshot.version,
        "published": True,
        "created": created,
    }

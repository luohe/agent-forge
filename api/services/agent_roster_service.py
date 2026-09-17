"""Agent roster read/detail/binding-resolution for the Console P0 surface.

Scope guard: only workspace-visible, app-backed roster Agents participate.
Workflow-only agents and cross-tenant records are never returned. All access
is bound by the full tenant owner chain; callers never pass an app id in.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import (
    APP_BACKED_AGENT_SOURCES,
    Agent,
    AgentConfigSnapshot,
    AgentScope,
    AgentStatus,
)
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelCredentialRef
from models.model import App, AppMode, InstalledApp
from models.provider import Provider, ProviderCredential, ProviderModel, ProviderModelCredential


class AgentConfigNotReadyError(Exception):
    """Raised when a composer save/lookup cannot produce a runnable config."""


class UnsupportedRuntimeConfigError(Exception):
    """Raised when the submitted soul carries fields outside the P0 whitelist."""


class RosterAgentNotFoundError(Exception):
    """Raised when a composer write targets an agent unreachable for the tenant.

    Distinct from AgentConfigNotReadyError so the controller can map an
    unreachable/cross-tenant agent to 404, matching the read endpoints, instead
    of reporting a 422 "config not ready".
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
    """Return one page of roster agents plus a has_more flag.

    ``sort_by`` currently orders by last-modified; the parameter is accepted
    for forward compatibility with the roster toolbar.
    """
    conditions = _roster_conditions(tenant_id)
    if name:
        conditions.append(Agent.name.ilike(f"%{name}%"))
    if is_created_by_me:
        conditions.append(Agent.created_by == account_id)

    statement = (
        select(Agent).where(*conditions).order_by(Agent.updated_at.desc()).limit(limit + 1).offset((page - 1) * limit)
    )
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


_PROVIDER_CREDENTIAL_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_CREDENTIAL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})
_SUPPORTED_MODEL_PROVIDERS = frozenset({"anthropic", "langgenius/anthropic/anthropic"})
_UNSUPPORTED_MODEL_PROVIDER_MESSAGE = "model provider is not supported by the Agent runtime"


def _validate_supported_model_provider(config: AgentSoulConfig) -> None:
    model = config.model
    if model is None or model.model_provider.strip() not in _SUPPORTED_MODEL_PROVIDERS:
        raise AgentConfigNotReadyError(_UNSUPPORTED_MODEL_PROVIDER_MESSAGE)


def _freeze_current_credential_ref(*, session: Session, tenant_id: str, config: AgentSoulConfig) -> None:
    """Resolve an omitted ref from the model's explicit current credential pointer."""
    model = config.model
    if model is None or "credential_ref" in model.model_fields_set:
        return
    provider = model.model_provider.strip()
    model_pointer = session.scalar(
        select(ProviderModel.credential_id).where(
            ProviderModel.tenant_id == tenant_id,
            ProviderModel.provider_name == provider,
            ProviderModel.model_name == model.model,
            ProviderModel.model_type == ModelType.LLM,
            ProviderModel.is_valid.is_(True),
        )
    )
    if model_pointer:
        model.credential_ref = AgentSoulModelCredentialRef(type="model", id=model_pointer, provider=provider)
        return
    provider_pointer = session.scalar(
        select(Provider.credential_id).where(
            Provider.tenant_id == tenant_id,
            Provider.provider_name == provider,
            Provider.is_valid.is_(True),
        )
    )
    if provider_pointer:
        model.credential_ref = AgentSoulModelCredentialRef(type="provider", id=provider_pointer, provider=provider)
        return
    raise AgentConfigNotReadyError("an explicit current model credential is required")


def _validate_credential_ref(*, session: Session, tenant_id: str, config: AgentSoulConfig) -> None:
    model = config.model
    if model is None or model.credential_ref is None:
        raise AgentConfigNotReadyError("an explicit model credential_ref is required")
    ref = model.credential_ref
    provider = (ref.provider or "").strip()
    if not ref.id or not ref.type or not provider:
        raise AgentConfigNotReadyError("credential_ref type, id, and provider are required")
    if provider != model.model_provider.strip():
        raise AgentConfigNotReadyError("model credential_ref provider must match model_provider")
    if ref.type in _PROVIDER_CREDENTIAL_TYPES:
        exists = session.scalar(
            select(ProviderCredential.id).where(
                ProviderCredential.id == ref.id,
                ProviderCredential.tenant_id == tenant_id,
                ProviderCredential.provider_name == provider,
            )
        )
    elif ref.type in _MODEL_CREDENTIAL_TYPES:
        exists = session.scalar(
            select(ProviderModelCredential.id).where(
                ProviderModelCredential.id == ref.id,
                ProviderModelCredential.tenant_id == tenant_id,
                ProviderModelCredential.provider_name == provider,
                ProviderModelCredential.model_name == model.model,
                ProviderModelCredential.model_type == ModelType.LLM,
            )
        )
    else:
        raise AgentConfigNotReadyError("unsupported model credential_ref type")
    if exists is None:
        raise AgentConfigNotReadyError("model credential_ref is not valid for tenant/provider/model")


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
    credential_ref = config.model.credential_ref
    if credential_ref is not None:
        if not credential_ref.id or not credential_ref.type or not credential_ref.provider:
            raise AgentConfigNotReadyError("credential_ref type, id, and provider are required")
        if credential_ref.provider != config.model.model_provider:
            raise AgentConfigNotReadyError("model credential_ref provider must match model_provider")
    if not config.prompt.system_prompt.strip():
        raise AgentConfigNotReadyError("system_prompt must not be empty")
    return config


def get_composer(*, session: Session, tenant_id: str, agent_id: str) -> dict | None:
    """Return the current active config and readiness for a roster agent."""
    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None:
        return None
    snapshot = (
        session.get(AgentConfigSnapshot, agent.active_config_snapshot_id) if agent.active_config_snapshot_id else None
    )
    return {
        "agent_soul": snapshot.config_snapshot_dict if snapshot else {},
        "active_config_snapshot": ({"id": snapshot.id, "version": snapshot.version} if snapshot else None),
        "runtime_ready": agent.active_config_has_model,
    }


def save_composer(
    *,
    session: Session,
    tenant_id: str,
    agent_id: str,
    account_id: str,
    soul: dict,
) -> dict:
    """Validate, then atomically create and activate a new immutable snapshot.

    Locks the agent row, no-ops when the submitted config matches the active
    snapshot, otherwise creates the next version and flips the active pointer
    and has_model flag in the same transaction.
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
    _validate_supported_model_provider(config)
    _freeze_current_credential_ref(session=session, tenant_id=tenant_id, config=config)
    _validate_credential_ref(session=session, tenant_id=tenant_id, config=config)

    current = (
        session.get(AgentConfigSnapshot, agent.active_config_snapshot_id) if agent.active_config_snapshot_id else None
    )
    if current is not None and current.config_snapshot_dict == config.model_dump():
        return {"snapshot_id": current.id, "version": current.version, "runtime_ready": True, "created": False}

    next_version = (
        session.scalar(select(func.max(AgentConfigSnapshot.version)).where(AgentConfigSnapshot.agent_id == agent.id))
        or 0
    ) + 1
    snapshot = AgentConfigSnapshot(
        tenant_id=tenant_id,
        agent_id=agent.id,
        version=next_version,
        config_snapshot=config,
        summary=f"Console save v{next_version}",
        created_by=account_id,
    )
    session.add(snapshot)
    session.flush()

    agent.active_config_snapshot_id = snapshot.id
    agent.active_config_has_model = True
    agent.updated_by = account_id
    session.commit()

    return {"snapshot_id": snapshot.id, "version": snapshot.version, "runtime_ready": True, "created": True}


def _ensure_installed_app(*, session: Session, app: App) -> None:
    """Idempotently register the app in the tenant's installed-app list.

    The console sidebar's "published web apps" list is driven by ``InstalledApp``
    rows. A self-published agent is its own owner, so ``app_owner_tenant_id``
    equals the app's tenant. Guarded by the ``unique_tenant_app`` constraint;
    a pre-existing row (re-publish) is left untouched. Flushed within the
    caller's transaction so it commits atomically with the publish flip.
    """
    existing = session.scalar(
        select(InstalledApp.id).where(
            InstalledApp.tenant_id == app.tenant_id,
            InstalledApp.app_id == app.id,
        )
    )
    if existing is not None:
        return
    session.add(
        InstalledApp(
            tenant_id=app.tenant_id,
            app_id=app.id,
            app_owner_tenant_id=app.tenant_id,
        )
    )
    session.flush()


def publish_agent(
    *,
    session: Session,
    tenant_id: str,
    agent_id: str,
    account_id: str,
) -> dict:
    """Mark the agent's active snapshot as the published runtime configuration.

    Locks the agent row, requires a runnable active snapshot (a model-bearing
    snapshot must already be activated by the composer), then flips
    ``active_config_is_published`` so the published resolver stops failing closed.

    ``published`` is the resulting state (always True on success). ``created``
    reports whether *this* call flipped the flag false→True; it is for the
    response/audit only and must NOT gate the container rebuild — the caller
    always rebuilds the published container because a re-publish after a config
    change activates a new active snapshot while the flag was already True, and
    the model carries no "which snapshot was published" field to distinguish
    that. Re-building an unchanged published container is harmless (C6 drift
    no-ops when applied == desired).
    """
    agent = session.scalars(
        select(Agent).where(Agent.id == agent_id, *_roster_conditions(tenant_id)).with_for_update()
    ).one_or_none()
    if agent is None:
        raise RosterAgentNotFoundError("agent not found")

    if not agent.active_config_snapshot_id or not agent.active_config_has_model:
        raise AgentConfigNotReadyError("a runnable active configuration is required before publishing")

    snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
    if snapshot is None or snapshot.tenant_id != tenant_id or snapshot.agent_id != agent.id:
        raise AgentConfigNotReadyError("active configuration snapshot not found")
    _validate_supported_model_provider(snapshot.config_snapshot)
    model = snapshot.config_snapshot.model
    credential_ref = model.credential_ref if model is not None else None
    if credential_ref is None or not credential_ref.id or not credential_ref.type or not credential_ref.provider:
        raise AgentConfigNotReadyError("active configuration requires a complete model credential_ref")
    _validate_credential_ref(session=session, tenant_id=tenant_id, config=snapshot.config_snapshot)

    created = not agent.active_config_is_published
    agent.active_config_is_published = True
    agent.updated_by = account_id

    # Surface the published agent in the tenant's console sidebar. Scoped to the
    # agent's bound app (its Site drives the /agent/{code} web share the sidebar
    # links to); an agent without an app_id has no web share and is skipped.
    if agent.app_id:
        app = session.get(App, agent.app_id)
        if app is not None and app.tenant_id == tenant_id:
            _ensure_installed_app(session=session, app=app)

    session.commit()

    return {
        "snapshot_id": snapshot.id,
        "version": snapshot.version,
        "published": True,
        "created": created,
    }

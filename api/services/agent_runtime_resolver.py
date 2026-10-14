"""Role-aware identity and configuration resolution for Agent sessions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint as _config_fingerprint
from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    ResolvedRuntimeIdentity,
    RuntimeRequest,
    RuntimeRole,
)
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
    RuntimeTargetNotFound,
)
from models.agent import AgentConfigDraft, AgentConfigDraftType, AgentConfigSnapshot


@dataclass(frozen=True, slots=True)
class DesiredAgentConfig:
    """The config one runtime role should run.

    Preview prefers the shared draft and falls back to the active snapshot only
    when no draft row exists yet. Published reads the snapshot the publish
    action pointed at, and only when that snapshot is runnable.
    """

    source_kind: str
    source_id: str
    version: str
    config: Any
    config_dict: dict[str, Any]
    transitional: bool


def load_shared_draft(session: Session, *, tenant_id: str, agent_id: str) -> AgentConfigDraft | None:
    """Return the workspace-shared composer draft, never a per-account build draft."""
    return session.scalar(
        select(AgentConfigDraft).where(
            AgentConfigDraft.tenant_id == tenant_id,
            AgentConfigDraft.agent_id == agent_id,
            AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT,
            AgentConfigDraft.account_id.is_(None),
            AgentConfigDraft.draft_owner_key == "",
        )
    )


def load_desired_config(
    session: Session, *, tenant_id: str, agent: Any, runtime_role: RuntimeRole
) -> DesiredAgentConfig | None:
    """Resolve the config a role's container and model proxy must use.

    ``active_config_is_published`` is the draft-dirty flag. It does not select
    the published config and must not take a previously published agent offline.
    """
    snapshot = _owned_snapshot(session, tenant_id=tenant_id, agent=agent)
    if runtime_role is RuntimeRole.PUBLISHED:
        if snapshot is None or not getattr(agent, "active_config_has_model", False):
            return None
        return DesiredAgentConfig(
            source_kind="active_snapshot",
            source_id=str(snapshot.id),
            version=str(snapshot.version),
            config=snapshot.config_snapshot,
            config_dict=snapshot.config_snapshot_dict,
            transitional=False,
        )

    draft = load_shared_draft(session, tenant_id=tenant_id, agent_id=str(agent.id))
    if draft is not None and draft.tenant_id == tenant_id and draft.agent_id == str(agent.id):
        return DesiredAgentConfig(
            source_kind="draft",
            source_id=str(draft.id),
            version=str(draft.id),
            config=draft.config_snapshot,
            config_dict=draft.config_snapshot_dict,
            transitional=True,
        )
    if snapshot is None:
        return None
    return DesiredAgentConfig(
        source_kind="active_snapshot",
        source_id=str(snapshot.id),
        version=str(snapshot.version),
        config=snapshot.config_snapshot,
        config_dict=snapshot.config_snapshot_dict,
        transitional=True,
    )


def _owned_snapshot(session: Session, *, tenant_id: str, agent: Any) -> AgentConfigSnapshot | None:
    snapshot_id = getattr(agent, "active_config_snapshot_id", None)
    if not snapshot_id:
        return None
    snapshot = session.get(AgentConfigSnapshot, snapshot_id)
    if snapshot is None or snapshot.tenant_id != tenant_id or snapshot.agent_id != str(agent.id):
        return None
    return snapshot


class _SessionContext(Protocol):
    def __enter__(self) -> Session: ...
    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None: ...


PreviewResolver = Callable[..., tuple[Any, Any] | None]
PublishedResolver = Callable[..., Any | None]


class RoleAwareRuntimeResolver:
    """Resolve role-specific entry identities into one canonical runtime identity."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], _SessionContext],
        resolve_preview: PreviewResolver,
        resolve_published: PublishedResolver,
    ) -> None:
        self._session_factory = session_factory
        self._resolve_preview = resolve_preview
        self._resolve_published = resolve_published

    def resolve(self, request: RuntimeRequest) -> ResolvedRuntimeIdentity:
        if request.role is RuntimeRole.PREVIEW:
            return self._resolve_preview_identity(request)
        return self._resolve_published_identity(request)

    def _resolve_preview_identity(self, request: RuntimeRequest) -> ResolvedRuntimeIdentity:
        agent_id = request.requested_agent_id
        if not agent_id:
            raise RuntimeTargetNotFound("preview requires an agent id")

        with self._session_factory() as session:
            result = self._resolve_preview(
                session=session,
                tenant_id=request.principal.tenant_id,
                agent_id=agent_id,
            )
            if result is None:
                raise RuntimeTargetNotFound("agent not found")
            agent, app = result
            desired = load_desired_config(
                session,
                tenant_id=request.principal.tenant_id,
                agent=agent,
                runtime_role=RuntimeRole.PREVIEW,
            )
            if desired is None:
                raise RuntimeTargetNotFound("active Agent config not found")
            config_identity = ConfigIdentity(
                role=RuntimeRole.PREVIEW,
                source_kind=desired.source_kind,
                source_id=desired.source_id,
                version=desired.version,
                fingerprint=_config_fingerprint(desired.config_dict),
                transitional=desired.transitional,
            )
            return ResolvedRuntimeIdentity(
                tenant_id=request.principal.tenant_id,
                app_id=str(app.id),
                agent_id=str(agent.id),
                config_identity=config_identity,
            )

    def _resolve_published_identity(self, request: RuntimeRequest) -> ResolvedRuntimeIdentity:
        app_id = request.principal.authenticated_app_id
        if not app_id:
            raise RuntimeTargetNotFound("published runtime requires an authenticated app")
        with self._session_factory() as session:
            agent = self._resolve_published(
                session=session,
                tenant_id=request.principal.tenant_id,
                app_id=app_id,
            )
            if agent is None:
                raise RuntimeTargetNotFound("published Agent not found")
            if not getattr(agent, "active_config_has_model", False) or not agent.active_config_snapshot_id:
                raise AgentNotPublished("Agent has no published runtime configuration")
            desired = load_desired_config(
                session,
                tenant_id=request.principal.tenant_id,
                agent=agent,
                runtime_role=RuntimeRole.PUBLISHED,
            )
            if desired is None:
                raise RuntimeTargetNotFound("published Agent config not found")
            config_identity = ConfigIdentity(
                role=RuntimeRole.PUBLISHED,
                source_kind="frozen_snapshot",
                source_id=desired.source_id,
                version=desired.version,
                fingerprint=_config_fingerprint(desired.config_dict),
                transitional=False,
            )
            return ResolvedRuntimeIdentity(
                tenant_id=request.principal.tenant_id,
                app_id=app_id,
                agent_id=str(agent.id),
                config_identity=config_identity,
            )


def resolve_preview_agent_app(*, session: Session, tenant_id: str, agent_id: str) -> tuple[Any, Any] | None:
    from services.agent_roster_service import get_roster_agent, resolve_runtime_app

    agent = get_roster_agent(session=session, tenant_id=tenant_id, agent_id=agent_id)
    if agent is None:
        return None
    app = resolve_runtime_app(session=session, tenant_id=tenant_id, agent_id=agent_id)
    return (agent, app) if app is not None else None


def resolve_published_agent(*, session: Session, tenant_id: str, app_id: str) -> Any | None:
    from services.agent_roster_service import get_roster_agent_by_app_id

    return get_roster_agent_by_app_id(session=session, tenant_id=tenant_id, app_id=app_id)

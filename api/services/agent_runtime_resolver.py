"""Role-aware identity and configuration resolution for Agent sessions."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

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
from models.agent import AgentConfigSnapshot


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
            snapshot_id = agent.active_config_snapshot_id
            snapshot = session.get(AgentConfigSnapshot, snapshot_id) if snapshot_id else None
            if (
                snapshot is None
                or snapshot.tenant_id != request.principal.tenant_id
                or snapshot.agent_id != str(agent.id)
            ):
                raise RuntimeTargetNotFound("active Agent config not found")
            config_identity = ConfigIdentity(
                role=RuntimeRole.PREVIEW,
                source_kind="active_snapshot",
                source_id=str(snapshot.id),
                version=str(snapshot.version),
                fingerprint=_config_fingerprint(snapshot.config_snapshot_dict),
                transitional=True,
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
            if not agent.active_config_is_published or not agent.active_config_snapshot_id:
                raise AgentNotPublished("Agent has no published runtime configuration")
            snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
            if (
                snapshot is None
                or snapshot.tenant_id != request.principal.tenant_id
                or snapshot.agent_id != str(agent.id)
            ):
                raise RuntimeTargetNotFound("published Agent config not found")
            config_identity = ConfigIdentity(
                role=RuntimeRole.PUBLISHED,
                source_kind="frozen_snapshot",
                source_id=str(snapshot.id),
                version=str(snapshot.version),
                fingerprint=_config_fingerprint(snapshot.config_snapshot_dict),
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

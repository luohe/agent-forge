"""Production composition root for the shared Agent Session Runtime facade."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, NoReturn

import httpx

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentIOError,
    AttachmentTooLarge,
)
from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    ResolvedRuntimeIdentity,
    RuntimeRequest,
    RuntimeRole,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
)
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from models.agent_app_instance import Node
from services.agent_app_instance_service import AgentAppInstanceService
from services.agent_runtime_instance_adapter import AgentRuntimeInstanceAdapter
from services.agent_runtime_resolver import (
    RoleAwareRuntimeResolver,
    resolve_preview_agent_app,
    resolve_published_agent,
)
from services.agent_session_ownership import PreviewAppScopedSessionOwnership

if TYPE_CHECKING:
    from core.agent_sdk.application.session_management.contracts import SessionScope

logger = logging.getLogger(__name__)

_ATTACHMENT_ERRORS = {
    "attachment_invalid": AttachmentInvalid,
    "attachment_too_large": AttachmentTooLarge,
    "attachment_conflict": AttachmentConflict,
    "attachment_upload_unavailable": AttachmentIOError,
}


def _node_internal_url(trusted_node_id: str) -> str:
    with session_factory.create_session() as session:
        node = session.get(Node, trusted_node_id)
        internal_url = node.internal_url if node is not None else None
    if not internal_url:
        raise InstanceUnavailable(f"runtime node {trusted_node_id!r} is unavailable")
    return internal_url


class NodeSessionGatewayFactory:
    def for_node(self, trusted_node_id: str):
        from core.agent_sdk.adapters.node_session_gateway import NodeSessionGateway

        return NodeSessionGateway(
            NodeAgentClient(transport=NodeHttpTransport(), node_url=_node_internal_url(trusted_node_id))
        )


class NodeWorkspaceGatewayFactory:
    def for_node(self, trusted_node_id: str):
        from core.agent_sdk.adapters.node_workspace_gateway import NodeWorkspaceGateway

        return NodeWorkspaceGateway(
            NodeAgentClient(transport=NodeHttpTransport(), node_url=_node_internal_url(trusted_node_id))
        )


def _raise_attachment_upload_error(error: httpx.HTTPStatusError) -> NoReturn:
    try:
        payload = error.response.json()
    except (TypeError, ValueError):
        payload = None
    code = payload.get("code") if isinstance(payload, dict) else None
    attachment_error = _ATTACHMENT_ERRORS.get(code) if isinstance(code, str) else None
    if attachment_error is not None:
        raise attachment_error(code) from error
    raise InstanceUnavailable("runtime node rejected the attachment upload") from error


def upload_agent_attachment(request: RuntimeRequest, *, filename: str, media_type: str, content: bytes) -> dict:
    """Resolve trusted runtime ownership and relay one attachment to its bound Node."""
    identity = _build_resolver().resolve(request)
    instance = _build_instances().resolve(identity)
    if instance is None:
        raise InstanceInitializing("runtime instance is being provisioned")
    if instance.status == "maintenance":
        raise InstanceMaintenance("runtime instance is in maintenance mode")
    if instance.status == "unavailable" and instance.fault_code:
        raise InstanceConfigFault(f"runtime instance has a terminal fault: {instance.fault_code}")
    if instance.status not in {"ready", "running", "stopped"}:
        raise InstanceUnavailable("runtime instance is not serviceable")
    if not instance.node_id:
        raise InstanceUnavailable("runtime node is unavailable")
    client = NodeAgentClient(transport=NodeHttpTransport(), node_url=_node_internal_url(instance.node_id))
    try:
        return client.upload_attachment(
            instance.key,
            filename,
            media_type,
            content,
            tenant_id=identity.tenant_id,
            instance_id=instance.instance_id,
            generation=instance.generation,
        )
    except httpx.HTTPStatusError as error:
        _raise_attachment_upload_error(error)
    except httpx.RequestError as error:
        raise InstanceUnavailable("runtime node is unreachable") from error


def _build_resolver() -> RoleAwareRuntimeResolver:
    return RoleAwareRuntimeResolver(
        session_factory=session_factory.create_session,
        resolve_preview=resolve_preview_agent_app,
        resolve_published=resolve_published_agent,
    )


def _build_instances() -> AgentRuntimeInstanceAdapter:
    service = AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        app_resolver=lambda tenant_id, agent_id: _resolve_app_id(tenant_id, agent_id),
        node_index=RedisNodeInstanceIndex(redis_client),
    )
    return AgentRuntimeInstanceAdapter(service=service, provision=_queue_provision, rebuild=_queue_rebuild)


def build_agent_workspace_facade():
    from core.agent_sdk.application.workspace.facade import AgentWorkspaceFacade

    return AgentWorkspaceFacade(
        resolver=_build_resolver(),
        instances=_build_instances(),
        gateways=NodeWorkspaceGatewayFactory(),
    )


def build_agent_session_runtime_facade(session_gate=None) -> AgentSessionRuntimeFacade:
    from core.agent_sdk.adapters.redis_takeover_registry import RedisTakeoverRegistry

    return AgentSessionRuntimeFacade(
        resolver=_build_resolver(),
        ownership=PreviewAppScopedSessionOwnership(),
        instances=_build_instances(),
        gateways=NodeSessionGatewayFactory(),
        takeover=RedisTakeoverRegistry(redis_client),
        session_gate=session_gate,
    )


def _resolve_node_for_scope(scope: SessionScope) -> str | None:
    """Resolve which Node hosts ``scope``'s app+runtime role (None if no instance).

    The delete/run-status adapters need a concrete Node from the management-plane
    ``SessionScope`` (tenant + app + runtime role). The instance adapter resolves
    it via ``get_instance(app_id, runtime_role, tenant_id)``; the identity's
    config fields are placeholders because node resolution only reads tenant/app/
    role.
    """
    # ``source_kind`` is a placeholder for node resolution (which reads only
    # tenant/app/role), but keep it semantically correct per role so a future
    # source_kind-aware node selection does not mis-route a published delete.
    source_kind = "frozen_snapshot" if scope.runtime_role == RuntimeRole.PUBLISHED else "draft"
    identity = ResolvedRuntimeIdentity(
        tenant_id=scope.tenant_id,
        app_id=scope.app_id,
        agent_id="",
        config_identity=ConfigIdentity(
            role=scope.runtime_role,
            source_kind=source_kind,
            source_id="",
            version="",
            fingerprint="",
        ),
    )
    instance = _build_instances().resolve(identity)
    return instance.node_id if (instance is not None and instance.node_id) else None


def build_node_delete_port():
    from core.agent_sdk.adapters.node_session_delete import NodeSessionDeletePort

    return NodeSessionDeletePort(
        gateway_factory=NodeSessionGatewayFactory().for_node,
        resolve_node=_resolve_node_for_scope,
    )


def build_run_status_port():
    from core.agent_sdk.adapters.node_session_run_status import NodeSessionRunStatusPort

    return NodeSessionRunStatusPort(
        gateway_factory=NodeSessionGatewayFactory().for_node,
        resolve_node=_resolve_node_for_scope,
    )


def build_system_triggered_session_service():
    from services.agent_session_management_composition import build_session_lifecycle_gate
    from services.system_triggered_session_service import SystemTriggeredSessionService

    # Trigger runs share the same first-message Catalog projection as console/web
    # send: with the management gate wired, a triggered run inserts its
    # agent_sessions row (published scope) so the webapp session list can see it
    # (trigger-session-catalog-visibility Phase 1).
    return SystemTriggeredSessionService(
        facade=build_agent_session_runtime_facade(session_gate=build_session_lifecycle_gate()),
        session_factory=session_factory,
        clock=time.monotonic,
    )


def _resolve_app_id(tenant_id: str, agent_id: str) -> str | None:
    result = None
    with session_factory.create_session() as session:
        resolved = resolve_preview_agent_app(session=session, tenant_id=tenant_id, agent_id=agent_id)
        if resolved is not None:
            _, app = resolved
            result = str(app.id)
    return result


def _queue_provision(app_id: str, runtime_role: RuntimeRole) -> None:
    from tasks.create_agent_app_instance_task import queue_agent_app_instance_refresh

    try:
        # Provision shares the rebuild single-flight slot (decision 5): refresh_config
        # internally delegates to create_instance when no serviceable row exists, so
        # a cold provision is rate-limited the same way a rebuild is.
        queue_agent_app_instance_refresh(app_id, runtime_role.value)
    except Exception:
        logger.exception("Failed to queue lazy provisioning for app %s (role %s)", app_id, runtime_role.value)


def _queue_rebuild(app_id: str, runtime_role: RuntimeRole) -> None:
    from tasks.create_agent_app_instance_task import queue_agent_app_instance_refresh

    try:
        queue_agent_app_instance_refresh(app_id, runtime_role.value)
    except Exception:
        logger.exception("Failed to queue rebuild for app %s (role %s)", app_id, runtime_role.value)

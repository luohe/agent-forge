"""Legacy Preview file-upload transport retained until attachment materialization."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from flask import request
from werkzeug.exceptions import NotFound

from configs import dify_config
from controllers.console.agent.error import (
    AppInstanceConfigFaultHTTPError,
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    EmptyMessageHTTPError,
)
from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.exceptions import (
    AppInstanceConfigFault,
    AppInstanceInitializing,
    AppInstanceMaintenance,
    AppInstanceUnavailable,
)
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from models import Account
from models.agent_app_instance import Node
from services.agent_app_instance_service import AgentAppInstanceService
from services.agent_roster_service import resolve_runtime_app


def upload_preview_file(*, current_user: Account, agent_id: UUID) -> tuple[dict[str, Any], int]:
    tenant_id = current_user.current_tenant_id
    app_id = _resolve_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
    if app_id is None:
        raise NotFound("Agent not found")
    service = _build_instance_service()
    try:
        resolved = service.resolve_for_request(
            agent_id=str(agent_id),
            tenant_id=tenant_id,
            runtime_role=RuntimeRole.PREVIEW,
            require_serviceable=True,
        )
    except AppInstanceConfigFault as exc:
        raise AppInstanceConfigFaultHTTPError() from exc
    except AppInstanceUnavailable as exc:
        raise AppInstanceUnavailableHTTPError() from exc
    except AppInstanceMaintenance as exc:
        raise AppInstanceMaintenanceHTTPError() from exc
    except AppInstanceInitializing as exc:
        raise AppInstanceInitializingHTTPError() from exc
    client = _build_node_client(resolved.node_id)
    uploaded = request.files.get("file")
    if uploaded is None:
        raise EmptyMessageHTTPError()
    return (
        client.upload(
            resolved.key,
            uploaded.filename or "file",
            uploaded.read(),
            instance_id=resolved.instance_id,
            generation=resolved.generation,
        ),
        200,
    )


def _resolve_app_id(*, tenant_id: str, agent_id: str) -> str | None:
    with session_factory.create_session() as session:
        app = resolve_runtime_app(session=session, tenant_id=tenant_id, agent_id=agent_id)
        return str(app.id) if app is not None else None


def _build_instance_service() -> AgentAppInstanceService:
    return AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        app_resolver=lambda tenant_id, agent_id: _resolve_app_id(tenant_id=tenant_id, agent_id=agent_id),
        node_index=RedisNodeInstanceIndex(redis_client),
    )


def _build_node_client(node_id: str) -> NodeAgentClient:
    with session_factory.create_session() as session:
        node = session.get(Node, node_id)
        internal_url = node.internal_url if node is not None else None
    if not internal_url:
        internal_url = getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
    if not internal_url:
        raise AppInstanceUnavailableHTTPError()
    return NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url)

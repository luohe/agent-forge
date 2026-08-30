"""Console Preview session surface (contract §3) — thin agent-id-keyed controller.

The agent-id variant of the Preview session API. Every endpoint resolves the
bound App server-side from ``current_user.current_tenant_id`` (owner chain); a
cross-tenant or unbound agent is a uniform 404. The controller stays thin
(PoEAA): validate the payload, resolve the instance through the Task 10
``AgentAppInstanceService``, and forward to the bound node's Node Agent via the
Task 10 ``NodeAgentClient``. Message streaming is proxied with gevent
``stream_with_context`` — the Runner SSE flows through verbatim (contract §3.4),
first event ``message_accepted`` — while the control plane back-fills
``sdk_session_id`` off the envelope (G-7).

Payload guards (§3.1): ``text`` is UTF-8 ≤ 65536 bytes (413 over), and an empty
text with no files is 422. Domain faults translate at this boundary:
``AppInstanceUnavailable`` / ``AppInstanceMaintenance`` → 409, owner-chain miss →
404. This module does not touch ``chat.py``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    EmptyMessageHTTPError,
    MessageTooLargeHTTPError,
)
from controllers.console.wraps import (
    account_initialization_required,
    setup_required,
    with_current_user,
)
from core.agent_sdk.exceptions import AppInstanceInitializing, AppInstanceMaintenance, AppInstanceUnavailable
from libs.login import login_required
from models import Account
from models.agent_app_instance import AppInstanceStatus

logger = logging.getLogger(__name__)

_MAX_TEXT_BYTES = 65536

# Instance statuses for which the node can answer a message/history projection.
# Anything else (initializing / unavailable / maintenance / deleting) is reported
# by status alone, without a node call.
_SERVICEABLE_STATUSES = frozenset({AppInstanceStatus.READY, AppInstanceStatus.RUNNING, AppInstanceStatus.STOPPED})


# --- payload / response contracts (Pydantic v2, extra forbidden) -------------


class PreviewFileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    name: str


class PreviewMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    text: str = ""
    files: list[PreviewFileRef] = Field(default_factory=list)


class PreviewStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str


# --- composition seams (patched in tests; wired to Task 10 in production) -----


def resolve_preview_app_id(*, tenant_id: str, agent_id: str) -> str | None:
    """Owner-chain resolution: bound App id for a roster agent, or None → 404."""
    from core.db.session_factory import session_factory
    from services.agent_roster_service import resolve_runtime_app

    with session_factory.create_session() as session:
        app = resolve_runtime_app(session=session, tenant_id=tenant_id, agent_id=agent_id)
        return str(app.id) if app is not None else None


def build_instance_service() -> Any:
    """Construct the Task 10 AgentAppInstanceService wired to real infra."""
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from core.db.session_factory import session_factory
    from extensions.ext_redis import redis_client
    from services.agent_app_instance_service import AgentAppInstanceService

    return AgentAppInstanceService(
        session_factory=session_factory.create_session,
        redis_state=RedisRuntimeState(redis_client),
        runtime=None,
        app_resolver=lambda tenant_id, agent_id: resolve_preview_app_id(tenant_id=tenant_id, agent_id=agent_id),
    )


def build_node_client(node_id: str) -> tuple[Any, str]:
    """Construct a NodeAgentClient for the bound node; returns (client, node_id).

    The node's internal URL is read from the trusted ``nodes`` table (durable
    identity registered by the Node Agent at startup). Redis carries the volatile
    heartbeat/water-mark, but ``RedisRuntimeState`` is async and the Console API
    is a gevent sync stack (G-5), so the sync ``nodes`` row is the authority here.
    The gevent HTTP transport is injected; kept behind this seam so the controller
    and its tests do not depend on live node networking.
    """
    from configs import dify_config
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
    from core.db.session_factory import session_factory
    from models import Node

    with session_factory.create_session() as session:
        node = session.get(Node, node_id)
        internal_url = node.internal_url if node is not None else None

    if not internal_url:
        internal_url = getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
    if not internal_url:
        raise AppInstanceUnavailableHTTPError()

    return NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url), node_id


# --- helpers -----------------------------------------------------------------


def _require_app_id(*, tenant_id: str, agent_id: str) -> str:
    app_id = resolve_preview_app_id(tenant_id=tenant_id, agent_id=agent_id)
    if app_id is None:
        raise NotFound("Agent not found")
    return app_id


def _validate_message(payload: PreviewMessagePayload) -> None:
    if len(payload.text.encode("utf-8")) > _MAX_TEXT_BYTES:
        raise MessageTooLargeHTTPError()
    if not payload.text.strip() and not payload.files:
        raise EmptyMessageHTTPError()


def _resolve_serviceable(service: Any, *, agent_id: str, tenant_id: str) -> Any:
    try:
        return service.resolve_for_request(agent_id=agent_id, tenant_id=tenant_id, require_serviceable=True)
    except AppInstanceUnavailable as exc:
        raise AppInstanceUnavailableHTTPError() from exc
    except AppInstanceMaintenance as exc:
        raise AppInstanceMaintenanceHTTPError() from exc
    except AppInstanceInitializing as exc:
        raise AppInstanceInitializingHTTPError() from exc


def _trigger_provisioning(app_id: str, tenant_id: str) -> None:
    """Kick off async instance provisioning for an app that has no instance yet.

    The lazy (cold-path) counterpart to the ``app_was_created`` signal: an app
    whose instance was never provisioned (signal missed, or no node was online at
    creation) gets one enqueued on first Preview access. Idempotent and
    non-blocking — a duplicate enqueue is safe, and a broker hiccup must not turn
    a "still starting" answer into a 500.
    """
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    try:
        create_agent_app_instance_task.delay(app_id)
    except Exception:
        logger.exception("Failed to queue lazy provisioning for app %s", app_id)


def _sse_response(stream: Callable[[], Any]) -> Response:
    response = Response(stream_with_context(stream()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response


# --- endpoints ---------------------------------------------------------------


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions")
class PreviewSessionListApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        """Create a Preview session (server allocates the platform session id)."""
        from uuid import uuid4

        tenant_id = current_user.current_tenant_id
        _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        return {"session_id": str(uuid4())}, 201

    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        """List sessions for the bound App (projection from the node)."""
        tenant_id = current_user.current_tenant_id
        app_id = _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        service = build_instance_service()
        resolved = service.resolve_for_request(agent_id=str(agent_id), tenant_id=tenant_id)
        if resolved is None:
            return [], 200
        client, _ = build_node_client(resolved.node_id)
        return client.list_sessions(app_id), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/messages")
class PreviewSessionMessagesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
        """Send a message; stream the Runner SSE back verbatim (first: message_accepted)."""
        tenant_id = current_user.current_tenant_id
        app_id = _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        payload = PreviewMessagePayload.model_validate(request.get_json() or {})
        _validate_message(payload)

        service = build_instance_service()
        resolved = _resolve_serviceable(service, agent_id=str(agent_id), tenant_id=tenant_id)
        if resolved is None:
            # No instance yet (signal missed or no node was online at creation):
            # kick off provisioning and tell the client to wait, rather than 500.
            _trigger_provisioning(app_id, tenant_id)
            raise AppInstanceInitializingHTTPError()
        client, _ = build_node_client(resolved.node_id)

        body = payload.model_dump()

        def _stream():
            for chunk in client.stream_messages(resolved.app_id, str(session_id), body):
                yield chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk

        return _sse_response(_stream)


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/stop")
class PreviewSessionStopApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
        tenant_id = current_user.current_tenant_id
        _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        PreviewStopPayload.model_validate(request.get_json() or {})
        service = build_instance_service()
        resolved = _resolve_serviceable(service, agent_id=str(agent_id), tenant_id=tenant_id)
        client, _ = build_node_client(resolved.node_id)
        client.stop(resolved.app_id, str(session_id))
        return {"accepted": True}, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>")
class PreviewSessionDetailApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: UUID):
        """Return the App instance status + this session's message projection."""
        tenant_id = current_user.current_tenant_id
        app_id = _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        service = build_instance_service()
        resolved = service.resolve_for_request(agent_id=str(agent_id), tenant_id=tenant_id)
        if resolved is None:
            # The app exists (owner chain matched) but has no instance yet: kick off
            # provisioning and report "initializing" so the UI shows a starting
            # notice and polls, instead of a 404 that reads as "agent gone".
            _trigger_provisioning(app_id, tenant_id)
            return {
                "session_id": str(session_id),
                "instance_status": AppInstanceStatus.INITIALIZING.value,
                "messages": [],
            }, 200
        if resolved.status not in _SERVICEABLE_STATUSES:
            # Still starting / not serviceable: report status without a node call
            # (the node cannot answer a message projection for a down instance).
            return {
                "session_id": str(session_id),
                "instance_status": str(resolved.status),
                "messages": [],
            }, 200
        client, _ = build_node_client(resolved.node_id)
        messages = client.get_messages(app_id, str(session_id))
        return {
            "session_id": str(session_id),
            "instance_status": str(resolved.status),
            "messages": messages,
        }, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/files")
class PreviewSessionFilesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        """Upload a file to the bound App's workspace/uploads via the Node Agent."""
        tenant_id = current_user.current_tenant_id
        _require_app_id(tenant_id=tenant_id, agent_id=str(agent_id))
        service = build_instance_service()
        resolved = _resolve_serviceable(service, agent_id=str(agent_id), tenant_id=tenant_id)
        client, _ = build_node_client(resolved.node_id)

        uploaded = request.files.get("file")
        if uploaded is None:
            raise EmptyMessageHTTPError()
        content = uploaded.read()
        result = client.upload(resolved.app_id, uploaded.filename or "file", content)
        return result, 200

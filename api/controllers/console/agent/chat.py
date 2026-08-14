"""Console HTTP surface for agent-id-keyed chat debugging (P0).

These endpoints are keyed by ``agent_id`` only. The bound Agent App is resolved
server-side from ``current_user.current_tenant_id`` via
``resolve_runtime_app``; clients never supply ``tenant_id``, ``app_id``, or
``config_snapshot_id``. An unreachable or cross-tenant agent is a uniform 404.

They are the agent-id variant of ``controllers.console.agent_app.chat`` and
reuse its SSE helper, payload schema, and response models so both surfaces
behave identically. The one addition here is an SSE readiness precheck (see
``post`` below) that returns a clean 422 before the stream opens.
"""

from __future__ import annotations

from uuid import UUID, uuid4

from flask import Response, request, stream_with_context
from flask_restx import Resource
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import AgentConfigNotReadyHTTPError
from controllers.console.agent_app.chat import (
    AgentChatMessagePayload,
    AgentConversationPaginationResponse,
    AgentMessagePaginationResponse,
    _agent_service_session,
    _bounded_limit,
    _conversation_pagination_source,
    _message_pagination_source,
    build_agent_sse_response,
)
from controllers.console.wraps import (
    account_initialization_required,
    setup_required,
    with_current_user,
)
from extensions.ext_redis import redis_client
from libs.broadcast_channel.redis.streams_channel import StreamsBroadcastChannel
from libs.helper import dump_response
from libs.login import login_required
from models import Account
from services.agent_app_service import AgentAppService
from services.agent_roster_service import AgentConfigNotReadyError, resolve_runtime_app


@console_ns.route("/agent/<uuid:agent_id>/chat-messages")
class AgentChatMessageApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = AgentChatMessagePayload.model_validate(request.get_json() or {})

        # Resolve the binding and run the readiness precheck BEFORE the SSE
        # stream (and its immediate PING) starts: an unrunnable config surfaces
        # as a clean 422 instead of aborting an already-open text/event-stream.
        # The in-send gate stays as defense in depth.
        with _agent_service_session() as session:
            app = resolve_runtime_app(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if app is None:
                raise NotFound("Agent not found")
            try:
                AgentAppService.ensure_runnable(app_model=app, session=session)
            except AgentConfigNotReadyError as exc:
                raise AgentConfigNotReadyHTTPError(str(exc)) from exc

        task_id = str(uuid4())
        topic = StreamsBroadcastChannel(redis_client).topic(f"agent:{task_id}")

        def dispatch() -> None:
            with _agent_service_session() as session:
                AgentAppService.send_message(
                    app_model=app,
                    query=payload.query,
                    conversation_id=payload.conversation_id,
                    user=current_user,
                    invoke_from="web_app",
                    session=session,
                    task_id=task_id,
                )

        response_iter = build_agent_sse_response(topic=topic, dispatch=dispatch)
        return Response(stream_with_context(response_iter), mimetype="text/event-stream")


@console_ns.route("/agent/<uuid:agent_id>/chat-messages/<string:task_id>/stop")
class AgentChatStopApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, task_id: str):
        with _agent_service_session() as session:
            app = resolve_runtime_app(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if app is None:
                raise NotFound("Agent not found")
        AgentAppService.stop_message(
            app_model=app,
            task_id=task_id,
            user=current_user,
            invoke_from="web_app",
        )
        return {"result": "success"}, 200


@console_ns.route("/agent/<uuid:agent_id>/conversations")
class AgentConversationsApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        with _agent_service_session() as session:
            app = resolve_runtime_app(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if app is None:
                raise NotFound("Agent not found")
            pagination = AgentAppService.list_conversations(
                app_model=app,
                user=current_user,
                invoke_from="web_app",
                limit=_bounded_limit(),
                last_id=request.args.get("last_id") or None,
                session=session,
            )
            return dump_response(AgentConversationPaginationResponse, _conversation_pagination_source(pagination)), 200


@console_ns.route("/agent/<uuid:agent_id>/conversations/<uuid:conversation_id>/messages")
class AgentMessagesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, conversation_id: UUID):
        with _agent_service_session() as session:
            app = resolve_runtime_app(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if app is None:
                raise NotFound("Agent not found")
            pagination = AgentAppService.list_messages(
                app_model=app,
                conversation_id=str(conversation_id),
                user=current_user,
                invoke_from="web_app",
                limit=_bounded_limit(),
                first_id=request.args.get("first_id") or request.args.get("last_id") or None,
                session=session,
            )
            return dump_response(AgentMessagePaginationResponse, _message_pagination_source(pagination, session)), 200

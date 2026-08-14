from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from typing import Any
from uuid import UUID, uuid4

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from controllers.console import console_ns
from controllers.console.app.wraps import get_app_model
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    edit_permission_required,
    rbac_permission_required,
    setup_required,
    with_current_user,
)
from core.app.apps.streaming_utils import stream_topic_events
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from libs.broadcast_channel.redis.streams_channel import StreamsBroadcastChannel
from libs.helper import dump_response, to_timestamp, uuid_value
from libs.infinite_scroll_pagination import InfiniteScrollPagination
from libs.login import login_required
from models import Account, App, MessageAgentThought
from models.model import AppMode, Message
from services.agent_app_service import AgentAppService


class AgentChatMessagePayload(BaseModel):
    query: str = Field(min_length=1)
    conversation_id: str | None = None
    files: list[dict[str, Any]] = Field(default_factory=list)
    response_mode: str = "streaming"

    @field_validator("conversation_id", mode="before")
    @classmethod
    def blank_conversation_id_to_none(cls, value: str | None) -> str | None:
        if value == "":
            return None
        return value

    @field_validator("conversation_id")
    @classmethod
    def validate_conversation_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return uuid_value(value)


class AgentConversationResponse(BaseModel):
    id: str
    name: str
    status: str
    created_at: int
    updated_at: int

    @field_validator("status", mode="before")
    @classmethod
    def normalize_status(cls, value: object) -> str:
        return getattr(value, "value", str(value))

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def normalize_timestamp(cls, value: Any) -> int:
        return to_timestamp(value)


class AgentConversationPaginationResponse(BaseModel):
    data: list[AgentConversationResponse]
    has_more: bool
    limit: int


class AgentThoughtResponse(BaseModel):
    position: int
    tool: str | None = None
    tool_input: str | None = None
    observation: str | None = None
    created_at: int | None = None

    @field_validator("created_at", mode="before")
    @classmethod
    def normalize_created_at(cls, value: Any) -> int | None:
        if value is None:
            return None
        return to_timestamp(value)


class AgentMessageResponse(BaseModel):
    id: str
    conversation_id: str
    query: str
    answer: str
    created_at: int | None = None
    agent_thoughts: list[AgentThoughtResponse]

    @field_validator("created_at", mode="before")
    @classmethod
    def normalize_created_at(cls, value: Any) -> int | None:
        if value is None:
            return None
        return to_timestamp(value)


class AgentMessagePaginationResponse(BaseModel):
    data: list[AgentMessageResponse]
    has_more: bool
    limit: int


@console_ns.route("/agent-apps/<uuid:app_id>/chat-messages")
class ConsoleAgentChatMessageApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_TEST_AND_RUN)
    @get_app_model(mode=AppMode.AGENT)
    def post(self, current_user: Account, app_model: App):
        payload = AgentChatMessagePayload.model_validate(request.get_json() or {})
        task_id = str(uuid4())
        topic = StreamsBroadcastChannel(redis_client).topic(f"agent:{task_id}")

        def dispatch() -> None:
            with _agent_service_session() as session:
                AgentAppService.send_message(
                    app_model=app_model,
                    query=payload.query,
                    conversation_id=payload.conversation_id,
                    user=current_user,
                    invoke_from="web_app",
                    session=session,
                    task_id=task_id,
                )

        response_iter = build_agent_sse_response(topic=topic, dispatch=dispatch)
        return Response(stream_with_context(response_iter), mimetype="text/event-stream")


@console_ns.route("/agent-apps/<uuid:app_id>/chat-messages/<string:task_id>/stop")
class ConsoleAgentChatStopApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_TEST_AND_RUN)
    @get_app_model(mode=AppMode.AGENT)
    def post(self, current_user: Account, app_model: App, task_id: str):
        AgentAppService.stop_message(
            app_model=app_model,
            task_id=task_id,
            user=current_user,
            invoke_from="web_app",
        )
        return {"result": "success"}, 200


@console_ns.route("/agent-apps/<uuid:app_id>/conversations")
class ConsoleAgentConversationsApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_VIEW_LAYOUT)
    @get_app_model(mode=AppMode.AGENT)
    def get(self, current_user: Account, app_model: App):
        with _agent_service_session() as session:
            pagination = AgentAppService.list_conversations(
                app_model=app_model,
                user=current_user,
                invoke_from="web_app",
                limit=_bounded_limit(),
                last_id=request.args.get("last_id") or None,
                session=session,
            )
            return dump_response(AgentConversationPaginationResponse, _conversation_pagination_source(pagination)), 200


@console_ns.route("/agent-apps/<uuid:app_id>/conversations/<uuid:conversation_id>/messages")
class ConsoleAgentMessagesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_VIEW_LAYOUT)
    @get_app_model(mode=AppMode.AGENT)
    def get(self, current_user: Account, app_model: App, conversation_id: UUID):
        with _agent_service_session() as session:
            pagination = AgentAppService.list_messages(
                app_model=app_model,
                conversation_id=str(conversation_id),
                user=current_user,
                invoke_from="web_app",
                limit=_bounded_limit(),
                first_id=request.args.get("first_id") or request.args.get("last_id") or None,
                session=session,
            )
            return dump_response(AgentMessagePaginationResponse, _message_pagination_source(pagination, session)), 200


@console_ns.route("/agent-apps/<uuid:app_id>/conversations/<uuid:conversation_id>")
class ConsoleAgentConversationApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @get_app_model(mode=AppMode.AGENT)
    def delete(self, current_user: Account, app_model: App, conversation_id: UUID):
        with _agent_service_session() as session:
            AgentAppService.delete_conversation(
                app_model=app_model,
                conversation_id=str(conversation_id),
                user=current_user,
                invoke_from="web_app",
                session=session,
            )
        return "", 204


def build_agent_sse_response(
    *, topic: Any, dispatch: Callable[[], None]
) -> Generator[dict[str, Any] | str, None, None]:
    yield from stream_topic_events(
        topic=topic,
        idle_timeout=300,
        on_subscribe=dispatch,
        terminal_events=["message_end", "error"],
    )


def _agent_service_session() -> Session:
    return session_factory.create_session()


def _bounded_limit() -> int:
    return min(int(request.args.get("limit", 20)), 100)


def _conversation_pagination_source(pagination: InfiniteScrollPagination) -> dict[str, Any]:
    return {
        "data": list(pagination.data),
        "has_more": pagination.has_more,
        "limit": pagination.limit,
    }


def _message_pagination_source(pagination: InfiniteScrollPagination, session: Session) -> dict[str, Any]:
    return {
        "data": [
            _message_source(message, message.agent_thoughts_with_session(session=session))
            for message in pagination.data
        ],
        "has_more": pagination.has_more,
        "limit": pagination.limit,
    }


def _message_source(message: Message, thoughts: Sequence[MessageAgentThought]) -> dict[str, Any]:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "query": message.query,
        "answer": message.answer,
        "created_at": message.created_at,
        "agent_thoughts": thoughts,
    }

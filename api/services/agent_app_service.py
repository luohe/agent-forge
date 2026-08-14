from __future__ import annotations

import time
from decimal import Decimal
from typing import Literal
from uuid import uuid4

from sqlalchemy import asc, desc, select
from sqlalchemy.orm import Session

from core.agent_sdk.types import TaskPayload
from core.app.entities.app_invoke_entities import InvokeFrom
from extensions.ext_redis import redis_client
from libs.datetime_utils import naive_utc_now
from libs.infinite_scroll_pagination import InfiniteScrollPagination
from models import Account
from models.agent import (
    Agent,
    AgentConfigSnapshot,
    AgentRuntimeSession,
    AgentRuntimeSessionOwnerType,
    AgentRuntimeSessionStatus,
)
from models.enums import ConversationFromSource
from models.model import App, AppMode, Conversation, EndUser, Message
from services.agent_roster_service import AgentConfigNotReadyError

AGENT_TASK_QUEUE = "agent_tasks"
TASK_BELONG_TTL_SECONDS = 1800
TASK_STOPPED_TTL_SECONDS = 600
RUNNING_TASK_TTL_SECONDS = 3600

InvokeFromValue = Literal["web_app", "service_api"]


class AgentAppError(Exception):
    pass


class TaskConflictError(AgentAppError):
    pass


class PermissionDeniedError(AgentAppError, PermissionError):
    pass


class TaskNotFoundError(AgentAppError):
    pass


class AgentAppService:
    @staticmethod
    def send_message(
        *,
        app_model: App,
        query: str,
        conversation_id: str | None,
        user: Account | EndUser,
        invoke_from: str,
        session: Session,
        task_id: str | None = None,
    ) -> tuple[str, str]:
        _ensure_agent_app(app_model)
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query must not be empty")

        invoke_from_value = _normalize_invoke_from(invoke_from)
        agent = _load_bound_agent(app_model, session)
        conversation = _load_or_create_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=user,
            invoke_from=invoke_from_value,
            session=session,
        )
        running_key = _running_task_key(conversation.id)
        if redis_client.get(running_key):
            raise TaskConflictError("conversation already has a running Agent task")
        task_id = task_id or str(uuid4())
        _claim_running_task(running_key, task_id)

        message = _create_user_message(
            app_model=app_model,
            conversation=conversation,
            query=normalized_query,
            user=user,
            invoke_from=invoke_from_value,
        )
        session.add(message)
        session.flush()

        resume_session = _latest_runtime_session(
            tenant_id=app_model.tenant_id,
            app_id=app_model.id,
            agent_id=agent.id,
            conversation_id=conversation.id,
            config_snapshot_id=agent.active_config_snapshot_id,
            session=session,
        )
        payload = TaskPayload(
            task_id=task_id,
            app_id=app_model.id,
            agent_id=agent.id,
            config_snapshot_id=agent.active_config_snapshot_id,
            conversation_id=conversation.id,
            message_id=message.id,
            query=normalized_query,
            resume_session_id=resume_session.backend_run_id if resume_session else None,
            tenant_id=app_model.tenant_id,
            user_id=user.id,
            user_type=_user_type(invoke_from_value),
            invoke_from=invoke_from_value,
            created_at=int(time.time()),
        )

        task_belong_key = _task_belong_key(task_id)
        try:
            redis_client.setex(task_belong_key, TASK_BELONG_TTL_SECONDS, _user_key(user.id, invoke_from_value))
            redis_client.lpush(AGENT_TASK_QUEUE, payload.model_dump_json())
            session.commit()
        except Exception:
            session.rollback()
            redis_client.delete(task_belong_key)
            redis_client.delete(running_key)
            raise
        return task_id, f"agent:{task_id}"

    @staticmethod
    def stop_message(*, app_model: App, task_id: str, user: Account | EndUser, invoke_from: str) -> None:
        _ensure_agent_app(app_model)
        invoke_from_value = _normalize_invoke_from(invoke_from)
        owner = redis_client.get(_task_belong_key(task_id))
        if owner is None:
            return

        owner_text = owner.decode("utf-8") if isinstance(owner, bytes) else str(owner)
        if owner_text != _user_key(user.id, invoke_from_value):
            raise PermissionDeniedError("task does not belong to current user")

        redis_client.setex(_task_stopped_key(task_id), TASK_STOPPED_TTL_SECONDS, 1)

    @staticmethod
    def list_conversations(
        *,
        app_model: App,
        user: Account | EndUser,
        invoke_from: str,
        session: Session,
        limit: int,
        last_id: str | None = None,
        sort_by: str = "-updated_at",
    ) -> InfiniteScrollPagination:
        _ensure_agent_app(app_model)
        return _paginate_conversations(
            session=session,
            app_model=app_model,
            user=user,
            invoke_from=_normalize_invoke_from(invoke_from),
            last_id=last_id,
            limit=limit,
            sort_by=sort_by,
        )

    @staticmethod
    def delete_conversation(
        *,
        app_model: App,
        conversation_id: str,
        user: Account | EndUser,
        invoke_from: str,
        session: Session,
    ) -> None:
        _ensure_agent_app(app_model)
        invoke_from_value = _normalize_invoke_from(invoke_from)
        conversation = _load_existing_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=user,
            invoke_from=invoke_from_value,
            session=session,
        )
        conversation.is_deleted = True
        conversation.updated_at = naive_utc_now()
        session.commit()

    @staticmethod
    def list_messages(
        *,
        app_model: App,
        conversation_id: str,
        user: Account | EndUser,
        invoke_from: str,
        session: Session,
        limit: int,
        first_id: str | None = None,
        order: str = "asc",
    ) -> InfiniteScrollPagination:
        _ensure_agent_app(app_model)
        invoke_from_value = _normalize_invoke_from(invoke_from)
        conversation = _load_existing_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=user,
            invoke_from=invoke_from_value,
            session=session,
        )
        return _paginate_messages(
            session=session,
            conversation_id=conversation.id,
            first_id=first_id,
            limit=limit,
            order=order,
        )

    @staticmethod
    def ensure_runnable(*, app_model: App, session: Session) -> None:
        """Readiness precheck usable before entering the SSE stream.

        Raises AgentConfigNotReadyError when the bound agent's active config
        cannot run. Mirrors the in-send gate (defense in depth, both kept) so a
        POST chat handler can return a clean 422 before the stream (and its
        immediate PING) starts, instead of aborting an already-open SSE stream.
        """
        _ensure_agent_app(app_model)
        _load_bound_agent(app_model, session)


def _ensure_agent_app(app_model: App) -> None:
    if app_model.mode != AppMode.AGENT:
        raise ValueError("App is not an Agent App")


def _normalize_invoke_from(invoke_from: str) -> InvokeFromValue:
    if invoke_from == "web_app":
        return "web_app"
    if invoke_from == "service_api":
        return "service_api"
    raise ValueError("invoke_from must be web_app or service_api")


def _claim_running_task(running_key: str, task_id: str) -> None:
    claimed = redis_client.set(running_key, task_id, ex=RUNNING_TASK_TTL_SECONDS, nx=True)
    if not claimed:
        raise TaskConflictError("conversation already has a running Agent task")


def _load_bound_agent(app_model: App, session: Session) -> Agent:
    agent = app_model.agent_app_binding_with_session(session=session)
    if agent is None or not agent.active_config_snapshot_id:
        raise ValueError("Agent App has no active Agent configuration")
    _ensure_active_config_runnable(agent, session)
    return agent


def _ensure_active_config_runnable(agent: Agent, session: Session) -> None:
    """Fail closed when the bound Agent's active snapshot is not runnable.

    A runnable config needs a selected model and a non-blank system prompt.
    Mirrors the composer readiness rule so an unconfigured Agent App cannot
    dispatch a run.
    """
    snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
    if snapshot is None:
        raise AgentConfigNotReadyError("active Agent configuration snapshot is missing")
    config = snapshot.config_snapshot
    if config.model is None or not config.model.model:
        raise AgentConfigNotReadyError("model provider and model are required")
    if not config.prompt.system_prompt.strip():
        raise AgentConfigNotReadyError("system_prompt must not be empty")


def _load_or_create_conversation(
    *,
    app_model: App,
    conversation_id: str | None,
    user: Account | EndUser,
    invoke_from: InvokeFromValue,
    session: Session,
) -> Conversation:
    if conversation_id:
        return _load_existing_conversation(
            app_model=app_model,
            conversation_id=conversation_id,
            user=user,
            invoke_from=invoke_from,
            session=session,
        )

    conversation = Conversation(
        app_id=app_model.id,
        app_model_config_id=app_model.app_model_config_id,
        model_provider="",
        model_id="",
        mode=AppMode.AGENT,
        name="New conversation",
        inputs={},
        introduction="",
        system_instruction="",
        from_source=_conversation_source(invoke_from),
        from_account_id=user.id if invoke_from == "web_app" else None,
        from_end_user_id=user.id if invoke_from == "service_api" else None,
        invoke_from=_to_core_invoke_from(invoke_from),
    )
    session.add(conversation)
    session.flush()
    return conversation


def _load_existing_conversation(
    *,
    app_model: App,
    conversation_id: str,
    user: Account | EndUser,
    invoke_from: InvokeFromValue,
    session: Session,
) -> Conversation:
    conversation = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.app_id == app_model.id,
            Conversation.from_source == _conversation_source(invoke_from),
            Conversation.from_account_id == (user.id if invoke_from == "web_app" else None),
            Conversation.from_end_user_id == (user.id if invoke_from == "service_api" else None),
            Conversation.is_deleted == False,
        )
    )
    if conversation is None:
        raise PermissionDeniedError("conversation does not belong to Agent App or current user")
    return conversation


def _create_user_message(
    *,
    app_model: App,
    conversation: Conversation,
    query: str,
    user: Account | EndUser,
    invoke_from: InvokeFromValue,
) -> Message:
    return Message(
        app_id=app_model.id,
        model_provider="",
        model_id="",
        conversation_id=conversation.id,
        inputs={},
        query=query,
        message={},
        answer="",
        message_unit_price=Decimal(0),
        answer_unit_price=Decimal(0),
        total_price=Decimal(0),
        currency="USD",
        message_metadata="{}",
        from_source=_conversation_source(invoke_from),
        from_account_id=user.id if invoke_from == "web_app" else None,
        from_end_user_id=user.id if invoke_from == "service_api" else None,
        invoke_from=_to_core_invoke_from(invoke_from),
        app_mode=AppMode.AGENT,
    )


def _latest_runtime_session(
    *,
    tenant_id: str,
    app_id: str,
    agent_id: str,
    conversation_id: str,
    config_snapshot_id: str | None,
    session: Session,
) -> AgentRuntimeSession | None:
    conditions = [
        AgentRuntimeSession.tenant_id == tenant_id,
        AgentRuntimeSession.app_id == app_id,
        AgentRuntimeSession.owner_type == AgentRuntimeSessionOwnerType.CONVERSATION,
        AgentRuntimeSession.agent_id == agent_id,
        AgentRuntimeSession.conversation_id == conversation_id,
        AgentRuntimeSession.status == AgentRuntimeSessionStatus.ACTIVE,
    ]
    if config_snapshot_id:
        conditions.append(AgentRuntimeSession.agent_config_snapshot_id == config_snapshot_id)

    return session.scalar(
        select(AgentRuntimeSession).where(*conditions).order_by(AgentRuntimeSession.created_at.desc()).limit(1)
    )


def _paginate_conversations(
    *,
    session: Session,
    app_model: App,
    user: Account | EndUser,
    invoke_from: InvokeFromValue,
    last_id: str | None,
    limit: int,
    sort_by: str,
) -> InfiniteScrollPagination:
    sort_column = Conversation.updated_at
    sort_direction = desc
    if sort_by == "updated_at":
        sort_direction = asc
    elif sort_by not in {"-updated_at", "updated_at"}:
        raise ValueError("unsupported sort_by")

    stmt = select(Conversation).where(
        Conversation.app_id == app_model.id,
        Conversation.from_source == _conversation_source(invoke_from),
        Conversation.from_account_id == (user.id if invoke_from == "web_app" else None),
        Conversation.from_end_user_id == (user.id if invoke_from == "service_api" else None),
        Conversation.is_deleted == False,
    )
    if last_id:
        last_conversation = session.scalar(stmt.where(Conversation.id == last_id))
        if last_conversation is None:
            raise PermissionDeniedError("conversation does not belong to Agent App or current user")
        if sort_direction is desc:
            stmt = stmt.where(
                Conversation.updated_at <= last_conversation.updated_at,
                Conversation.id != last_conversation.id,
            )
        else:
            stmt = stmt.where(
                Conversation.updated_at >= last_conversation.updated_at,
                Conversation.id != last_conversation.id,
            )

    conversations = session.scalars(
        stmt.order_by(sort_direction(sort_column), sort_direction(Conversation.id)).limit(limit + 1)
    ).all()
    has_more = len(conversations) > limit
    if has_more:
        conversations = conversations[:limit]
    return InfiniteScrollPagination(data=conversations, limit=limit, has_more=has_more)


def _paginate_messages(
    *,
    session: Session,
    conversation_id: str,
    first_id: str | None,
    limit: int,
    order: str,
) -> InfiniteScrollPagination:
    stmt = select(Message).where(Message.conversation_id == conversation_id)
    if first_id:
        first_message = session.scalar(stmt.where(Message.id == first_id))
        if first_message is None:
            raise PermissionDeniedError("message does not belong to Agent conversation")
        stmt = stmt.where(Message.created_at < first_message.created_at, Message.id != first_message.id)

    messages = session.scalars(stmt.order_by(Message.created_at.desc()).limit(limit + 1)).all()
    has_more = len(messages) > limit
    if has_more:
        messages = messages[:limit]
    if order == "asc":
        messages = list(reversed(messages))
    elif order != "desc":
        raise ValueError("order must be asc or desc")
    return InfiniteScrollPagination(data=messages, limit=limit, has_more=has_more)


def _conversation_source(invoke_from: InvokeFromValue) -> ConversationFromSource:
    return ConversationFromSource.CONSOLE if invoke_from == "web_app" else ConversationFromSource.API


def _to_core_invoke_from(invoke_from: InvokeFromValue) -> InvokeFrom:
    return InvokeFrom.EXPLORE if invoke_from == "web_app" else InvokeFrom.SERVICE_API


def _user_type(invoke_from: InvokeFromValue) -> Literal["account", "end_user"]:
    return "account" if invoke_from == "web_app" else "end_user"


def _user_key(user_id: str, invoke_from: InvokeFromValue) -> str:
    return f"account-{user_id}" if invoke_from == "web_app" else f"end-user-{user_id}"


def _task_belong_key(task_id: str) -> str:
    return f"generate_task_belong:{task_id}"


def _task_stopped_key(task_id: str) -> str:
    return f"generate_task_stopped:{task_id}"


def _running_task_key(conversation_id: str) -> str:
    return f"agent_task_running:{conversation_id}"

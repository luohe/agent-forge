from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.adapter import ClaudeAdapter
from core.agent_sdk.credentials import get_anthropic_runtime_credentials
from core.agent_sdk.event_translator import build_thought_records, extract_final_answer, extract_usage, translate_event
from core.agent_sdk.exceptions import AgentConfigError
from core.agent_sdk.types import AgentEvent, SdkExecutionConfig, TaskPayload, TranslatedEvent
from core.agent_sdk.workspace import ensure_workspace
from extensions.redis_names import serialize_redis_name
from models.agent import (
    Agent,
    AgentConfigSnapshot,
    AgentRuntimeSession,
    AgentRuntimeSessionOwnerType,
    AgentRuntimeSessionStatus,
)
from models.agent_config_entities import AgentSoulConfig
from models.enums import MessageStatus
from models.model import App, Conversation, Message, MessageAgentThought

logger = logging.getLogger(__name__)

AGENT_TASK_QUEUE = "agent_tasks"
RUNNING_TASK_KEY_PREFIX = "agent_task_running"
STOPPED_TASK_KEY_PREFIX = "generate_task_stopped"
STREAM_RETENTION_SECONDS = 600
STREAM_MAX_LENGTH = 5000
WORKER_HEARTBEAT_SECONDS = 60
WORKER_HEARTBEAT_INTERVAL_SECONDS = 30


class AgentWorker:
    def __init__(
        self,
        *,
        redis,
        db_session_factory: Callable[[], Session],
        broadcast_redis,
        concurrency: int = 10,
        graceful_timeout: int = 60,
    ) -> None:
        self._redis = redis
        self._db_session_factory = db_session_factory
        self._broadcast_redis = broadcast_redis
        self._concurrency = concurrency
        self._graceful_timeout = graceful_timeout
        self._shutdown_event = asyncio.Event()
        self._in_flight: set[asyncio.Task[None]] = set()

    async def run_forever(self) -> None:
        semaphore = asyncio.Semaphore(self._concurrency)
        heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        try:
            while not self._shutdown_event.is_set():
                result = await self._redis.brpop(AGENT_TASK_QUEUE, timeout=1)
                if result is None:
                    continue

                _, raw_payload = result
                payload = TaskPayload.model_validate_json(_decode_payload(raw_payload))
                await semaphore.acquire()
                task = asyncio.create_task(self._dispatch(payload))
                self._in_flight.add(task)
                task.add_done_callback(self._in_flight.discard)
                task.add_done_callback(lambda _: semaphore.release())
        finally:
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task
            await self.shutdown()

    async def shutdown(self) -> None:
        self._shutdown_event.set()
        if not self._in_flight:
            return

        _, pending = await asyncio.wait(self._in_flight, timeout=self._graceful_timeout)
        for task in pending:
            task.cancel()

    async def _dispatch(self, payload: TaskPayload) -> None:
        try:
            await self._run_agent(payload)
        except Exception:
            logger.exception("Agent task failed: %s", payload.task_id)
            error_event = TranslatedEvent(
                event="error",
                data={
                    "event": "error",
                    "task_id": payload.task_id,
                    "status": 500,
                    "code": "internal_error",
                    "message": "Agent task failed",
                },
            )
            await asyncio.to_thread(self._save_failure, payload, error_event, [])
            await self._publish_event(payload.task_id, error_event)
        finally:
            await self._clear_running_task(payload.conversation_id)

    async def _run_agent(self, payload: TaskPayload) -> None:
        if await self._is_stopped(payload.task_id):
            await self._publish_stopped_event(payload.task_id)
            return

        ownership = await asyncio.to_thread(self._validate_payload_ownership, payload)
        workspace = ensure_workspace(payload.app_id)
        config = await asyncio.to_thread(self._build_execution_config, ownership)
        adapter = ClaudeAdapter()
        stop_event = asyncio.Event()
        stop_task = asyncio.create_task(self._poll_stop_signal(payload.task_id, stop_event, adapter))
        events: list[AgentEvent] = []
        terminal_event: TranslatedEvent | None = None

        try:
            try:
                async for event in adapter.execute(
                    payload.query,
                    workspace=workspace,
                    config=config,
                    resume_session_id=payload.resume_session_id,
                ):
                    if stop_event.is_set():
                        await self._publish_stopped_event(payload.task_id)
                        return

                    events.append(event)
                    translated = translate_event(
                        event,
                        task_id=payload.task_id,
                        message_id=payload.message_id,
                        conversation_id=payload.conversation_id,
                        created_at=int(time.time()),
                    )
                    if translated is None:
                        continue
                    if translated.event in {"message_end", "error"}:
                        terminal_event = translated
                        continue
                    await self._publish_event(payload.task_id, translated)
            except Exception:
                if stop_event.is_set():
                    await self._publish_stopped_event(payload.task_id)
                    return
                error_event = terminal_event if terminal_event and terminal_event.event == "error" else None
                error_event = error_event or TranslatedEvent(
                    event="error",
                    data={
                        "event": "error",
                        "task_id": payload.task_id,
                        "status": 500,
                        "code": "internal_error",
                        "message": "Agent task failed",
                    },
                )
                await asyncio.to_thread(self._save_failure, payload, error_event, events)
                await self._publish_event(payload.task_id, error_event)
                return
        finally:
            stop_task.cancel()
            with suppress(asyncio.CancelledError):
                await stop_task

        if stop_event.is_set():
            await self._publish_stopped_event(payload.task_id)
            return

        error_event = terminal_event if terminal_event and terminal_event.event == "error" else None
        if error_event is not None:
            await asyncio.to_thread(self._save_failure, payload, error_event, events)
            await self._publish_event(payload.task_id, error_event)
            return

        await asyncio.to_thread(self._save_results, payload, ownership.tenant_id, events, adapter.session_id)
        message_end = terminal_event or translate_event(
            AgentEvent(
                type="session_end",
                data={"usage": adapter.usage.model_dump(), "session_id": adapter.session_id},
            ),
            task_id=payload.task_id,
            message_id=payload.message_id,
            conversation_id=payload.conversation_id,
            created_at=int(time.time()),
        )
        if message_end is not None:
            await self._publish_event(payload.task_id, message_end)

    def _validate_payload_ownership(self, payload: TaskPayload) -> _TrustedOwnership:
        db_session = self._db_session_factory()
        try:
            row = db_session.execute(
                select(App.tenant_id, AgentConfigSnapshot.config_snapshot)
                .join(Conversation, Conversation.app_id == App.id)
                .join(Message, Message.conversation_id == Conversation.id)
                .join(Agent, (Agent.id == payload.agent_id) & (Agent.tenant_id == App.tenant_id))
                .join(
                    AgentConfigSnapshot,
                    (AgentConfigSnapshot.id == payload.config_snapshot_id)
                    & (AgentConfigSnapshot.tenant_id == App.tenant_id)
                    & (AgentConfigSnapshot.agent_id == Agent.id),
                )
                .where(
                    App.id == payload.app_id,
                    Agent.app_id == App.id,
                    Agent.active_config_snapshot_id == payload.config_snapshot_id,
                    Conversation.id == payload.conversation_id,
                    Message.id == payload.message_id,
                    Message.app_id == App.id,
                    AgentConfigSnapshot.tenant_id == App.tenant_id,
                )
            ).one_or_none()
            if row is None:
                raise PermissionError("Agent task resources do not share a trusted owner chain")
            return _TrustedOwnership(tenant_id=row.tenant_id, config_snapshot=row.config_snapshot)
        finally:
            db_session.close()

    def _build_execution_config(self, ownership: _TrustedOwnership) -> SdkExecutionConfig:
        snapshot = ownership.config_snapshot
        model_config = snapshot.model
        if model_config is None or not model_config.model:
            raise AgentConfigError("active Agent config snapshot is missing a model")
        system_prompt = snapshot.prompt.system_prompt
        if not system_prompt.strip():
            raise AgentConfigError("active Agent config snapshot is missing a system prompt")
        sdk_config = snapshot.sdk
        credentials = get_anthropic_runtime_credentials(
            tenant_id=ownership.tenant_id,
            provider=model_config.model_provider,
            model=model_config.model,
        )
        return SdkExecutionConfig(
            model=model_config.model,
            system_prompt=system_prompt,
            max_turns=sdk_config.max_turns,
            max_budget_tokens=sdk_config.max_budget_tokens,
            effort=sdk_config.effort,
            permission_mode=sdk_config.permission_mode,
            allowed_tools=sdk_config.allowed_tools,
            disallowed_tools=sdk_config.disallowed_tools,
            api_key=credentials.api_key,
            api_url=credentials.api_url,
        )

    def _save_failure(
        self,
        payload: TaskPayload,
        error_event: TranslatedEvent,
        events: list[AgentEvent],
    ) -> None:
        db_session = self._db_session_factory()
        try:
            message = db_session.execute(
                select(Message).where(
                    Message.id == payload.message_id,
                    Message.conversation_id == payload.conversation_id,
                    Message.app_id == payload.app_id,
                )
            ).scalar_one_or_none()
            if message is None:
                raise PermissionError("Message does not belong to Agent task resources")
            message.answer = extract_final_answer(events)
            message.status = MessageStatus.ERROR
            message.error = str(error_event.data.get("message") or "Agent task failed")
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def _save_results(
        self,
        payload: TaskPayload,
        trusted_tenant_id: str,
        events: list[AgentEvent],
        session_id: str | None,
    ) -> None:
        db_session = self._db_session_factory()
        try:
            answer = extract_final_answer(events)
            usage = extract_usage(events)
            thought_records = build_thought_records(
                events,
                message_id=payload.message_id,
                user_id=payload.user_id,
                user_role=payload.user_type,
            )
            self._persist_message_and_session(
                db_session,
                payload,
                trusted_tenant_id,
                answer,
                usage.model_dump(),
                thought_records,
                session_id,
            )
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise
        finally:
            db_session.close()

    def _persist_message_and_session(
        self,
        db_session: Session,
        payload: TaskPayload,
        trusted_tenant_id: str,
        answer: str,
        usage: dict[str, int],
        thought_records: list[dict[str, object]],
        session_id: str | None,
    ) -> None:
        message = db_session.execute(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .join(App, App.id == Message.app_id)
            .where(
                Message.id == payload.message_id,
                Message.conversation_id == payload.conversation_id,
                Message.app_id == payload.app_id,
                Conversation.id == payload.conversation_id,
                Conversation.app_id == payload.app_id,
                App.id == payload.app_id,
                App.tenant_id == trusted_tenant_id,
            )
        ).scalar_one_or_none()
        if message is None:
            raise PermissionError("Message does not belong to trusted Agent task resources")

        message.answer = answer
        message.message_metadata = json.dumps(
            {
                "usage": {
                    "prompt_tokens": usage["input_tokens"],
                    "completion_tokens": usage["output_tokens"],
                    "total_tokens": usage["total_tokens"],
                },
                "retriever_resources": [],
            },
            ensure_ascii=False,
        )

        for record in thought_records:
            db_session.add(MessageAgentThought(**record))

        runtime_session = self._find_runtime_session(
            db_session,
            tenant_id=trusted_tenant_id,
            payload=payload,
        ) or AgentRuntimeSession(
            tenant_id=trusted_tenant_id,
            app_id=payload.app_id,
            owner_type=AgentRuntimeSessionOwnerType.CONVERSATION,
            agent_id=payload.agent_id,
            backend_run_id=session_id,
            session_snapshot=json.dumps({"session_id": session_id}, ensure_ascii=False),
            agent_config_snapshot_id=payload.config_snapshot_id,
            composition_layer_specs="[]",
            conversation_id=payload.conversation_id,
            status=AgentRuntimeSessionStatus.ACTIVE,
        )
        runtime_session.backend_run_id = session_id
        runtime_session.session_snapshot = json.dumps({"session_id": session_id}, ensure_ascii=False)
        runtime_session.status = AgentRuntimeSessionStatus.ACTIVE
        db_session.add(runtime_session)

    def _find_runtime_session(
        self,
        db_session: Session,
        *,
        tenant_id: str,
        payload: TaskPayload,
    ) -> AgentRuntimeSession | None:
        return db_session.execute(
            select(AgentRuntimeSession).where(
                AgentRuntimeSession.tenant_id == tenant_id,
                AgentRuntimeSession.app_id == payload.app_id,
                AgentRuntimeSession.owner_type == AgentRuntimeSessionOwnerType.CONVERSATION,
                AgentRuntimeSession.agent_id == payload.agent_id,
                AgentRuntimeSession.conversation_id == payload.conversation_id,
                AgentRuntimeSession.agent_config_snapshot_id == payload.config_snapshot_id,
            )
        ).scalar_one_or_none()

    async def _poll_stop_signal(self, task_id: str, stop_event: asyncio.Event, adapter: ClaudeAdapter) -> None:
        while not stop_event.is_set():
            if await self._is_stopped(task_id):
                stop_event.set()
                await adapter.terminate()
                return
            await asyncio.sleep(1)

    async def _is_stopped(self, task_id: str) -> bool:
        return bool(await self._redis.get(f"{STOPPED_TASK_KEY_PREFIX}:{task_id}"))

    async def _publish_stopped_event(self, task_id: str) -> None:
        await self._publish_event(
            task_id,
            TranslatedEvent(
                event="error",
                data={
                    "event": "error",
                    "task_id": task_id,
                    "status": 499,
                    "code": "agent_stopped",
                    "message": "Task stopped by user",
                },
            ),
        )

    async def _publish_event(self, task_id: str, event: TranslatedEvent) -> None:
        key = serialize_redis_name(f"stream:agent:{task_id}")
        payload = json.dumps(event.data, ensure_ascii=False).encode()
        await self._broadcast_redis.xadd(key, {b"data": payload}, maxlen=STREAM_MAX_LENGTH)
        await self._broadcast_redis.expire(key, STREAM_RETENTION_SECONDS)

    async def _clear_running_task(self, conversation_id: str) -> None:
        await self._redis.delete(f"{RUNNING_TASK_KEY_PREFIX}:{conversation_id}")

    async def _heartbeat_loop(self) -> None:
        worker_id = str(uuid4())
        key = f"agent_worker:heartbeat:{worker_id}"
        while True:
            await self._redis.setex(key, WORKER_HEARTBEAT_SECONDS, str(time.time()))
            await asyncio.sleep(WORKER_HEARTBEAT_INTERVAL_SECONDS)


@dataclass(frozen=True)
class _TrustedOwnership:
    tenant_id: str
    config_snapshot: AgentSoulConfig


def _decode_payload(raw_payload: str | bytes | bytearray) -> str:
    if isinstance(raw_payload, str):
        return raw_payload
    return bytes(raw_payload).decode()

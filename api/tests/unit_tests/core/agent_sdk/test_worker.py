import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.exceptions import AdapterProcessError, AgentConfigError
from core.agent_sdk.types import AgentEvent, TaskPayload, TranslatedEvent
from core.agent_sdk.worker import AgentWorker, _TrustedOwnership
from models.agent import Agent, AgentConfigSnapshot, AgentRuntimeSession, AgentScope, AgentSource
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelConfig, AgentSoulPromptConfig
from models.enums import ConversationFromSource
from models.model import App, AppMode, Conversation, Message, MessageAgentThought

pytestmark = pytest.mark.usefixtures("_patch_worker_runtime_dependencies")


class FakeAdapter:
    def __init__(self) -> None:
        self.session_id = "sess-1"
        self.usage = SimpleNamespace(model_dump=lambda: {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3})
        self.terminated = False
        self.started = asyncio.Event()
        self.terminated_event = asyncio.Event()

    async def execute(self, query, *, workspace, config, resume_session_id=None):
        self.started.set()
        yield AgentEvent(type="assistant_message", data={"content": "hello"})
        yield AgentEvent(type="tool_use", data={"name": "Bash", "input": {"command": "pwd"}, "position": 1})
        yield AgentEvent(type="tool_result", data={"name": "Bash", "output": "/tmp", "position": 1})
        yield AgentEvent(type="session_end", data={"usage": {"input_tokens": 1, "output_tokens": 2}})

    async def terminate(self) -> None:
        self.terminated = True
        self.terminated_event.set()


class FailingAdapter(FakeAdapter):
    async def execute(self, query, *, workspace, config, resume_session_id=None):
        self.started.set()
        yield AgentEvent(type="assistant_message", data={"content": "upstream error text"})
        yield AgentEvent(type="session_end", data={"usage": {}})
        raise AdapterProcessError("Claude CLI exited with 1")


class BlockingAdapter(FakeAdapter):
    async def execute(self, query, *, workspace, config, resume_session_id=None):
        self.started.set()
        yield AgentEvent(type="assistant_message", data={"content": "partial"})
        await self.terminated_event.wait()
        raise RuntimeError("adapter terminated")


APP_ID = "550e8400-e29b-41d4-a716-446655440000"
AGENT_ID = "550e8400-e29b-41d4-a716-446655440001"
SNAPSHOT_ID = "550e8400-e29b-41d4-a716-446655440002"
CONVERSATION_ID = "550e8400-e29b-41d4-a716-446655440003"
MESSAGE_ID = "550e8400-e29b-41d4-a716-446655440004"
TENANT_ID = "550e8400-e29b-41d4-a716-446655440005"
USER_ID = "550e8400-e29b-41d4-a716-446655440006"


@pytest.fixture
def _patch_worker_runtime_dependencies(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.worker.get_anthropic_runtime_credentials",
        lambda **kwargs: SimpleNamespace(api_key=f"sk-{kwargs['tenant_id']}", api_url="https://api.example.com"),
    )
    monkeypatch.setattr("core.agent_sdk.worker.ensure_workspace", lambda app_id: tmp_path / app_id)


def payload() -> TaskPayload:
    return TaskPayload(
        task_id="task-1",
        app_id=APP_ID,
        agent_id=AGENT_ID,
        config_snapshot_id=SNAPSHOT_ID,
        conversation_id=CONVERSATION_ID,
        message_id=MESSAGE_ID,
        query="hello",
        tenant_id="untrusted-tenant",
        user_id=USER_ID,
        user_type="account",
        invoke_from="web_app",
        created_at=1723536000,
    )


def test_publish_event_uses_stream_topic_wire_format() -> None:
    async def run() -> None:
        redis = AsyncMock()
        broadcast_redis = AsyncMock()
        worker = AgentWorker(redis=redis, db_session_factory=Mock(), broadcast_redis=broadcast_redis)

        await worker._publish_event(
            "task-1", TranslatedEvent(event="message", data={"event": "message", "answer": "hi"})
        )

        key = broadcast_redis.xadd.await_args.args[0]
        fields = broadcast_redis.xadd.await_args.args[1]
        assert "stream:agent:task-1" in key
        assert b"data" in fields
        assert json.loads(fields[b"data"].decode()) == {"event": "message", "answer": "hi"}
        broadcast_redis.expire.assert_awaited_with(key, 600)

    asyncio.run(run())


def test_dispatch_publishes_error_when_run_agent_fails() -> None:
    async def run() -> None:
        redis = AsyncMock()
        broadcast_redis = AsyncMock()
        worker = AgentWorker(redis=redis, db_session_factory=Mock(), broadcast_redis=broadcast_redis)
        worker._run_agent = AsyncMock(side_effect=RuntimeError("boom"))

        await worker._dispatch(payload())

        written = json.loads(broadcast_redis.xadd.await_args.args[1][b"data"].decode())
        assert written["event"] == "error"
        assert written["code"] == "internal_error"
        redis.delete.assert_awaited_with(f"agent_task_running:{CONVERSATION_ID}")

    asyncio.run(run())


def test_run_agent_terminates_adapter_and_publishes_agent_stopped_on_stop_signal(
    sqlite_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        _seed_agent_task_rows(sqlite_session_factory)
        redis = AsyncMock()
        redis.get.side_effect = [None, b"1"]
        broadcast_redis = AsyncMock()
        adapter = BlockingAdapter()
        monkeypatch.setattr("core.agent_sdk.worker.ClaudeAdapter", lambda: adapter)
        worker = AgentWorker(redis=redis, db_session_factory=sqlite_session_factory, broadcast_redis=broadcast_redis)

        await worker._dispatch(payload())

        assert adapter.terminated is True
        written_events = [json.loads(call.args[1][b"data"].decode()) for call in broadcast_redis.xadd.await_args_list]
        assert any(event["event"] == "error" and event["code"] == "agent_stopped" for event in written_events)
        assert all(event.get("code") != "internal_error" for event in written_events)
        redis.delete.assert_awaited_with(f"agent_task_running:{CONVERSATION_ID}")

    asyncio.run(run())


def test_failed_adapter_publishes_one_error_terminal_event_and_persists_failure(
    sqlite_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        _seed_agent_task_rows(sqlite_session_factory)
        redis = AsyncMock()
        redis.get.return_value = None
        broadcast_redis = AsyncMock()
        monkeypatch.setattr("core.agent_sdk.worker.ClaudeAdapter", FailingAdapter)
        worker = AgentWorker(redis=redis, db_session_factory=sqlite_session_factory, broadcast_redis=broadcast_redis)

        await worker._dispatch(payload())

        written_events = [json.loads(call.args[1][b"data"].decode()) for call in broadcast_redis.xadd.await_args_list]
        terminal_events = [event for event in written_events if event["event"] in {"message_end", "error"}]
        assert terminal_events == [
            {
                "event": "error",
                "task_id": "task-1",
                "status": 500,
                "code": "internal_error",
                "message": "Agent task failed",
            }
        ]

        with sqlite_session_factory() as session:
            message = session.get(Message, MESSAGE_ID)
            assert message.status.value == "error"
            assert message.answer == "upstream error text"
            assert message.error == "Agent task failed"

    asyncio.run(run())


def test_dispatch_clears_running_key_on_success(
    sqlite_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def run() -> None:
        _seed_agent_task_rows(sqlite_session_factory)
        redis = AsyncMock()
        redis.get.return_value = None
        adapter = FakeAdapter()
        monkeypatch.setattr("core.agent_sdk.worker.ClaudeAdapter", lambda: adapter)
        worker = AgentWorker(redis=redis, db_session_factory=sqlite_session_factory, broadcast_redis=AsyncMock())

        await worker._dispatch(payload())

        redis.delete.assert_awaited_with(f"agent_task_running:{CONVERSATION_ID}")

    asyncio.run(run())


def test_validate_payload_ownership_uses_trusted_db_state_and_rejects_mismatched_message(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    _seed_agent_task_rows(sqlite_session_factory)
    worker = AgentWorker(redis=AsyncMock(), db_session_factory=sqlite_session_factory, broadcast_redis=AsyncMock())
    trusted = worker._validate_payload_ownership(payload())
    mismatched = payload().model_copy(update={"message_id": "550e8400-e29b-41d4-a716-446655440099"})

    assert trusted.tenant_id == TENANT_ID
    with pytest.raises(PermissionError):
        worker._validate_payload_ownership(mismatched)


def test_build_execution_config_reads_credentials_for_selected_model(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, str]] = []

    def fake_credentials(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(api_key="sk-selected", api_url="https://api.example.com")

    monkeypatch.setattr("core.agent_sdk.worker.get_anthropic_runtime_credentials", fake_credentials)
    worker = AgentWorker(redis=AsyncMock(), db_session_factory=Mock(), broadcast_redis=AsyncMock())
    ownership = _TrustedOwnership(
        tenant_id=TENANT_ID,
        config_snapshot=AgentSoulConfig(
            model=AgentSoulModelConfig(
                plugin_id="langgenius/anthropic",
                model_provider="langgenius/anthropic/anthropic",
                model="claude-opus-5",
            ),
            prompt=AgentSoulPromptConfig(system_prompt="You are helpful."),
        ),
    )

    config = worker._build_execution_config(ownership)

    assert calls == [
        {
            "tenant_id": TENANT_ID,
            "provider": "langgenius/anthropic/anthropic",
            "model": "claude-opus-5",
        }
    ]
    assert config.api_key == "sk-selected"
    assert config.api_url == "https://api.example.com"


def test_build_execution_config_rejects_snapshot_without_model() -> None:
    worker = AgentWorker(redis=AsyncMock(), db_session_factory=Mock(), broadcast_redis=AsyncMock())
    ownership = _TrustedOwnership(tenant_id=TENANT_ID, config_snapshot=AgentSoulConfig())

    with pytest.raises(AgentConfigError):
        worker._build_execution_config(ownership)


def test_save_results_persists_message_thoughts_and_runtime_session(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    _seed_agent_task_rows(sqlite_session_factory)
    worker = AgentWorker(redis=AsyncMock(), db_session_factory=sqlite_session_factory, broadcast_redis=AsyncMock())

    worker._save_results(payload(), TENANT_ID, list(_fake_events()), "sess-1")

    with sqlite_session_factory() as session:
        message = session.get(Message, MESSAGE_ID)
        assert message.answer == "hello"
        assert json.loads(message.message_metadata) == {
            "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
            "retriever_resources": [],
        }
        thought = session.scalar(select(MessageAgentThought).where(MessageAgentThought.message_id == MESSAGE_ID))
        assert thought.tool == "Bash"
        runtime_session = session.scalar(
            select(AgentRuntimeSession).where(AgentRuntimeSession.conversation_id == CONVERSATION_ID)
        )
        assert runtime_session.tenant_id == TENANT_ID
        assert runtime_session.backend_run_id == "sess-1"


def _fake_events() -> tuple[AgentEvent, ...]:
    return (
        AgentEvent(type="assistant_message", data={"content": "hello"}),
        AgentEvent(type="tool_use", data={"name": "Bash", "input": {"command": "pwd"}, "position": 1}),
        AgentEvent(type="tool_result", data={"name": "Bash", "output": "/tmp", "position": 1}),
        AgentEvent(type="session_end", data={"usage": {"input_tokens": 1, "output_tokens": 2}}),
    )


def _seed_agent_task_rows(sqlite_session_factory: sessionmaker[Session]) -> None:
    with sqlite_session_factory() as session:
        app = App(
            id=APP_ID,
            tenant_id=TENANT_ID,
            name="Agent App",
            description="",
            mode=AppMode.AGENT,
            icon_type=None,
            icon="",
            icon_background="",
            enable_site=True,
            enable_api=True,
        )
        agent = Agent(
            id=AGENT_ID,
            tenant_id=TENANT_ID,
            name="Agent",
            description="",
            role="",
            scope=AgentScope.ROSTER,
            source=AgentSource.AGENT_APP,
            app_id=APP_ID,
            active_config_snapshot_id=SNAPSHOT_ID,
            active_config_has_model=True,
            active_config_is_published=True,
        )
        snapshot = AgentConfigSnapshot(
            id=SNAPSHOT_ID,
            tenant_id=TENANT_ID,
            agent_id=AGENT_ID,
            version=1,
            config_snapshot=AgentSoulConfig(
                model=AgentSoulModelConfig(
                    plugin_id="anthropic",
                    model_provider="anthropic",
                    model="claude-sonnet-5",
                ),
                prompt=AgentSoulPromptConfig(system_prompt="You are a helpful agent."),
            ),
        )
        conversation = Conversation(
            id=CONVERSATION_ID,
            app_id=APP_ID,
            app_model_config_id=None,
            model_provider="",
            model_id="",
            mode=AppMode.AGENT,
            name="Existing conversation",
            inputs={},
            introduction="",
            system_instruction="",
            from_source=ConversationFromSource.CONSOLE,
            from_account_id=USER_ID,
            from_end_user_id=None,
        )
        message = Message(
            id=MESSAGE_ID,
            app_id=APP_ID,
            model_provider="",
            model_id="",
            conversation_id=CONVERSATION_ID,
            inputs={},
            query="hello",
            message={},
            answer="",
            message_unit_price=Decimal(0),
            answer_unit_price=Decimal(0),
            total_price=Decimal(0),
            currency="USD",
            message_metadata="{}",
            from_source=ConversationFromSource.CONSOLE,
            from_account_id=USER_ID,
            from_end_user_id=None,
            app_mode=AppMode.AGENT,
        )
        session.add_all([app, agent, snapshot, conversation, message])
        session.commit()

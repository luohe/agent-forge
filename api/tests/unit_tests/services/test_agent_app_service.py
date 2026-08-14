import json
from dataclasses import dataclass
from decimal import Decimal
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from models.agent import (
    Agent,
    AgentConfigSnapshot,
    AgentRuntimeSession,
    AgentRuntimeSessionOwnerType,
    AgentRuntimeSessionStatus,
    AgentScope,
    AgentSource,
)
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelConfig, AgentSoulPromptConfig
from models.enums import ConversationFromSource
from models.model import App, AppMode, Conversation, Message
from services.agent_app_service import AgentAppService, TaskConflictError
from services.agent_roster_service import AgentConfigNotReadyError


def _runnable_soul() -> AgentSoulConfig:
    return AgentSoulConfig(
        model=AgentSoulModelConfig(plugin_id="anthropic", model_provider="anthropic", model="claude-sonnet-5"),
        prompt=AgentSoulPromptConfig(system_prompt="You are a helpful agent."),
    )


@dataclass
class AgentAppFixture:
    app: App
    agent: Agent
    snapshot: AgentConfigSnapshot
    conversation: Conversation


@pytest.fixture
def agent_app_fixture(sqlite_session: Session) -> AgentAppFixture:
    app = App(
        id="app-agent-1",
        tenant_id="tenant-1",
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
        id="agent-1",
        tenant_id="tenant-1",
        name="Agent App",
        description="",
        role="",
        scope=AgentScope.ROSTER,
        source=AgentSource.AGENT_APP,
        app_id=app.id,
        active_config_snapshot_id="snapshot-1",
        active_config_has_model=True,
        active_config_is_published=True,
        created_by="account-1",
        updated_by="account-1",
    )
    snapshot = AgentConfigSnapshot(
        id="snapshot-1",
        tenant_id="tenant-1",
        agent_id=agent.id,
        version=1,
        config_snapshot=_runnable_soul(),
        created_by="account-1",
    )
    conversation = Conversation(
        id="conversation-1",
        app_id=app.id,
        app_model_config_id=None,
        model_provider="",
        model_id="",
        mode=AppMode.AGENT,
        name="Existing conversation",
        inputs={},
        introduction="",
        system_instruction="",
        from_source=ConversationFromSource.CONSOLE,
        from_account_id="account-1",
        from_end_user_id=None,
    )
    sqlite_session.add_all([app, agent, snapshot, conversation])
    sqlite_session.commit()
    return AgentAppFixture(app=app, agent=agent, snapshot=snapshot, conversation=conversation)


@pytest.fixture
def chat_app_fixture(sqlite_session: Session) -> AgentAppFixture:
    app = App(
        id="app-chat-1",
        tenant_id="tenant-1",
        name="Chat App",
        description="",
        mode=AppMode.CHAT,
        icon_type=None,
        icon="",
        icon_background="",
        enable_site=True,
        enable_api=True,
    )
    sqlite_session.add(app)
    sqlite_session.commit()
    return AgentAppFixture(app=app, agent=Mock(), snapshot=Mock(), conversation=Mock())


def test_send_message_creates_task_payload_without_api_key(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = None
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)
    monkeypatch.setattr("services.agent_app_service.uuid4", lambda: "task-1")
    user = Mock(id="account-1")

    task_id, topic_key = AgentAppService.send_message(
        app_model=agent_app_fixture.app,
        query="hello",
        conversation_id=None,
        user=user,
        invoke_from="web_app",
        session=sqlite_session,
    )

    assert task_id == "task-1"
    assert topic_key == "agent:task-1"
    raw_payload = redis_mock.lpush.call_args.args[1]
    payload = json.loads(raw_payload)
    assert payload["task_id"] == "task-1"
    assert payload["app_id"] == agent_app_fixture.app.id
    assert payload["tenant_id"] == agent_app_fixture.app.tenant_id
    assert payload["query"] == "hello"
    assert payload["resume_session_id"] is None
    assert "api_key" not in payload
    redis_mock.setex.assert_any_call(f"generate_task_belong:{task_id}", 1800, "account-account-1")


def test_send_message_uses_caller_supplied_task_id(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = None
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)
    user = Mock(id="account-1")

    task_id, topic_key = AgentAppService.send_message(
        app_model=agent_app_fixture.app,
        query="hello",
        conversation_id=agent_app_fixture.conversation.id,
        user=user,
        invoke_from="web_app",
        session=sqlite_session,
        task_id="task-controller-1",
    )

    assert task_id == "task-controller-1"
    assert topic_key == "agent:task-controller-1"
    redis_mock.set.assert_called_once_with("agent_task_running:conversation-1", "task-controller-1", ex=3600, nx=True)
    raw_payload = redis_mock.lpush.call_args.args[1]
    payload = json.loads(raw_payload)
    assert payload["task_id"] == "task-controller-1"


def test_send_message_rejects_agent_with_unconfigured_snapshot(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    agent_app_fixture.snapshot.config_snapshot = AgentSoulConfig()
    sqlite_session.commit()
    redis_mock = Mock()
    redis_mock.get.return_value = None
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    with pytest.raises(AgentConfigNotReadyError):
        AgentAppService.send_message(
            app_model=agent_app_fixture.app,
            query="hello",
            conversation_id=None,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_send_message_rejects_non_agent_app(sqlite_session: Session, chat_app_fixture: AgentAppFixture) -> None:
    assert chat_app_fixture.app.mode != AppMode.AGENT

    with pytest.raises(ValueError, match="Agent App"):
        AgentAppService.send_message(
            app_model=chat_app_fixture.app,
            query="hello",
            conversation_id=None,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_send_message_rejects_conversation_with_running_task(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = b"task-existing"
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    with pytest.raises(TaskConflictError):
        AgentAppService.send_message(
            app_model=agent_app_fixture.app,
            query="hello",
            conversation_id=agent_app_fixture.conversation.id,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_send_message_uses_active_runtime_session_as_resume_id(
    monkeypatch: pytest.MonkeyPatch, sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = None
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)
    monkeypatch.setattr("services.agent_app_service.uuid4", lambda: "task-1")
    sqlite_session.add(
        AgentRuntimeSession(
            tenant_id=agent_app_fixture.app.tenant_id,
            app_id=agent_app_fixture.app.id,
            owner_type=AgentRuntimeSessionOwnerType.CONVERSATION,
            agent_id=agent_app_fixture.agent.id,
            backend_run_id="backend-run-1",
            session_snapshot="{}",
            agent_config_snapshot_id=agent_app_fixture.snapshot.id,
            composition_layer_specs="[]",
            conversation_id=agent_app_fixture.conversation.id,
            status=AgentRuntimeSessionStatus.ACTIVE,
        )
    )
    sqlite_session.commit()

    AgentAppService.send_message(
        app_model=agent_app_fixture.app,
        query="hello",
        conversation_id=agent_app_fixture.conversation.id,
        user=Mock(id="account-1"),
        invoke_from="web_app",
        session=sqlite_session,
    )

    payload = json.loads(redis_mock.lpush.call_args.args[1])
    assert payload["resume_session_id"] == "backend-run-1"


def test_send_message_rejects_conversation_from_other_app(
    sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    other_conversation = Conversation(
        id="conversation-other-app",
        app_id="other-app",
        app_model_config_id=None,
        model_provider="",
        model_id="",
        mode=AppMode.AGENT,
        name="Other app conversation",
        inputs={},
        introduction="",
        system_instruction="",
        from_source=ConversationFromSource.CONSOLE,
        from_account_id="account-1",
        from_end_user_id=None,
    )
    sqlite_session.add(other_conversation)
    sqlite_session.commit()

    with pytest.raises(PermissionError, match="conversation"):
        AgentAppService.send_message(
            app_model=agent_app_fixture.app,
            query="hello",
            conversation_id=other_conversation.id,
            user=Mock(id="account-1"),
            invoke_from="web_app",
            session=sqlite_session,
        )


def test_ensure_runnable_passes_for_ready_config(sqlite_session: Session, agent_app_fixture: AgentAppFixture) -> None:
    # A precheck usable before entering the SSE stream: ready config must not raise.
    AgentAppService.ensure_runnable(app_model=agent_app_fixture.app, session=sqlite_session)


def test_ensure_runnable_raises_for_unconfigured_config(
    sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    agent_app_fixture.snapshot.config_snapshot = AgentSoulConfig()
    sqlite_session.commit()

    with pytest.raises(AgentConfigNotReadyError):
        AgentAppService.ensure_runnable(app_model=agent_app_fixture.app, session=sqlite_session)


def test_stop_message_sets_stop_key_after_owner_check(
    monkeypatch: pytest.MonkeyPatch, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = b"account-account-1"
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    AgentAppService.stop_message(
        app_model=agent_app_fixture.app,
        task_id="task-1",
        user=Mock(id="account-1"),
        invoke_from="web_app",
    )

    redis_mock.setex.assert_called_with("generate_task_stopped:task-1", 600, 1)


def test_stop_message_rejects_other_user_task(
    monkeypatch: pytest.MonkeyPatch, agent_app_fixture: AgentAppFixture
) -> None:
    redis_mock = Mock()
    redis_mock.get.return_value = b"account-account-2"
    monkeypatch.setattr("services.agent_app_service.redis_client", redis_mock)

    with pytest.raises(PermissionError, match="task"):
        AgentAppService.stop_message(
            app_model=agent_app_fixture.app,
            task_id="task-1",
            user=Mock(id="account-1"),
            invoke_from="web_app",
        )

    redis_mock.setex.assert_not_called()


def test_list_and_delete_conversation_are_scoped_to_app_and_user(
    sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    visible = AgentAppService.list_conversations(
        app_model=agent_app_fixture.app,
        user=Mock(id="account-1"),
        invoke_from="web_app",
        session=sqlite_session,
        limit=10,
    )
    assert [conversation.id for conversation in visible.data] == [agent_app_fixture.conversation.id]

    AgentAppService.delete_conversation(
        app_model=agent_app_fixture.app,
        conversation_id=agent_app_fixture.conversation.id,
        user=Mock(id="account-1"),
        invoke_from="web_app",
        session=sqlite_session,
    )

    sqlite_session.expire_all()
    assert sqlite_session.get(Conversation, agent_app_fixture.conversation.id).is_deleted is True


def test_list_messages_are_scoped_to_valid_conversation(
    sqlite_session: Session, agent_app_fixture: AgentAppFixture
) -> None:
    message = Message(
        id="message-1",
        app_id=agent_app_fixture.app.id,
        model_provider="",
        model_id="",
        conversation_id=agent_app_fixture.conversation.id,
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
        from_account_id="account-1",
        from_end_user_id=None,
        app_mode=AppMode.AGENT,
    )
    sqlite_session.add(message)
    sqlite_session.commit()

    messages = AgentAppService.list_messages(
        app_model=agent_app_fixture.app,
        conversation_id=agent_app_fixture.conversation.id,
        user=Mock(id="account-1"),
        invoke_from="web_app",
        session=sqlite_session,
        limit=10,
    )

    assert [item.id for item in messages.data] == [message.id]

from inspect import unwrap
from unittest.mock import Mock

import pytest
from flask import Flask, Response
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.chat import (
    AgentChatMessageApi,
    AgentChatStopApi,
    AgentConversationsApi,
    AgentMessagesApi,
)
from controllers.console.agent.error import AgentConfigNotReadyHTTPError
from libs.infinite_scroll_pagination import InfiniteScrollPagination
from services.agent_roster_service import AgentConfigNotReadyError

_AGENT_ID = "00000000-0000-0000-0000-000000000001"
_CONVERSATION_ID = "00000000-0000-0000-0000-0000000000cc"


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def test_agent_chat_routes_are_registered_under_agent_id() -> None:
    assert _urls_for(AgentChatMessageApi) == {"/agent/<uuid:agent_id>/chat-messages"}
    assert _urls_for(AgentChatStopApi) == {"/agent/<uuid:agent_id>/chat-messages/<string:task_id>/stop"}
    assert _urls_for(AgentConversationsApi) == {"/agent/<uuid:agent_id>/conversations"}
    assert _urls_for(AgentMessagesApi) == {"/agent/<uuid:agent_id>/conversations/<uuid:conversation_id>/messages"}


def test_agent_chat_resolves_binding_and_delegates(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # The bound App must come from the server-side resolver, never from client input.
    fake_app = Mock(id="app-resolved-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.ensure_runnable", Mock())
    send = Mock(return_value=("task-1", "agent:task-1"))
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.send_message", send)

    captured: dict[str, object] = {}

    def fake_build(*, topic, dispatch):
        captured["dispatch"] = dispatch
        return iter(['data: {"event": "message_end"}\n\n'])

    monkeypatch.setattr("controllers.console.agent.chat.build_agent_sse_response", fake_build)

    api = AgentChatMessageApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages", method="POST", json={"query": "hi"}):
        response = unwrap(api.post)(api, current_user=current_user, agent_id=_AGENT_ID)
        # Fire the closure the SSE stream would have run on subscribe.
        captured["dispatch"]()  # type: ignore[operator]

    assert isinstance(response, Response)
    assert response.mimetype == "text/event-stream"
    send.assert_called_once()
    assert send.call_args.kwargs["app_model"] is fake_app
    assert send.call_args.kwargs["query"] == "hi"
    assert send.call_args.kwargs["user"] is current_user
    assert send.call_args.kwargs["task_id"]  # server-generated


def test_agent_chat_cross_tenant_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=None))
    build = Mock()
    monkeypatch.setattr("controllers.console.agent.chat.build_agent_sse_response", build)
    api = AgentChatMessageApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages", method="POST", json={"query": "hi"}):
        with pytest.raises(NotFound):
            unwrap(api.post)(api, current_user=current_user, agent_id=_AGENT_ID)

    build.assert_not_called()


def test_agent_chat_precheck_returns_422_before_entering_stream(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    # SSE readiness precheck: an unrunnable config must surface as a clean 422
    # BEFORE the stream (and its immediate PING) starts. Evidence: the SSE
    # builder is never entered.
    fake_app = Mock(id="app-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    monkeypatch.setattr(
        "controllers.console.agent.chat.AgentAppService.ensure_runnable",
        Mock(side_effect=AgentConfigNotReadyError("model provider and model are required")),
    )
    build = Mock()
    monkeypatch.setattr("controllers.console.agent.chat.build_agent_sse_response", build)
    api = AgentChatMessageApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages", method="POST", json={"query": "hi"}):
        with pytest.raises(AgentConfigNotReadyHTTPError) as exc_info:
            unwrap(api.post)(api, current_user=current_user, agent_id=_AGENT_ID)

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "agent_config_not_ready"
    build.assert_not_called()


def test_agent_stop_resolves_and_delegates(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = Mock(id="app-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    stop = Mock()
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.stop_message", stop)
    api = AgentChatStopApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages/task-x/stop", method="POST"):
        body, status = unwrap(api.post)(api, current_user=current_user, agent_id=_AGENT_ID, task_id="task-x")

    assert status == 200
    assert body == {"result": "success"}
    stop.assert_called_once_with(app_model=fake_app, task_id="task-x", user=current_user, invoke_from="web_app")


def test_agent_stop_cross_tenant_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=None))
    stop = Mock()
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.stop_message", stop)
    api = AgentChatStopApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages/task-x/stop", method="POST"):
        with pytest.raises(NotFound):
            unwrap(api.post)(api, current_user=current_user, agent_id=_AGENT_ID, task_id="task-x")

    stop.assert_not_called()


def test_agent_conversations_resolves_and_delegates(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = Mock(id="app-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    pagination = InfiniteScrollPagination(data=[], limit=20, has_more=False)
    list_conversations = Mock(return_value=pagination)
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.list_conversations", list_conversations)
    api = AgentConversationsApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(f"/agent/{_AGENT_ID}/conversations"):
        body, status = unwrap(api.get)(api, current_user=current_user, agent_id=_AGENT_ID)

    assert status == 200
    assert body == {"data": [], "has_more": False, "limit": 20}
    assert list_conversations.call_args.kwargs["app_model"] is fake_app
    assert list_conversations.call_args.kwargs["invoke_from"] == "web_app"


def test_agent_conversations_cross_tenant_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=None))
    list_conversations = Mock()
    monkeypatch.setattr("controllers.console.agent.chat.AgentAppService.list_conversations", list_conversations)
    api = AgentConversationsApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context(f"/agent/{_AGENT_ID}/conversations"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=current_user, agent_id=_AGENT_ID)

    list_conversations.assert_not_called()


def test_agent_messages_resolves_and_delegates(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = Mock(id="app-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    list_chat_messages = Mock(return_value={"data": [], "has_more": False, "limit": 20})
    monkeypatch.setattr("controllers.console.agent.chat._list_chat_messages", list_chat_messages)
    api = AgentMessagesApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(
        f"/agent/{_AGENT_ID}/conversations/{_CONVERSATION_ID}/messages?conversation_id={_CONVERSATION_ID}"
    ):
        body, status = unwrap(api.get)(
            api, current_user=current_user, agent_id=_AGENT_ID, conversation_id=_CONVERSATION_ID
        )

    assert status == 200
    assert body == {"data": [], "has_more": False, "limit": 20}
    assert list_chat_messages.call_args.kwargs["app_model"] is fake_app
    assert list_chat_messages.call_args.kwargs["current_user"] is current_user


def test_agent_chat_messages_get_uses_generated_contract_shape(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = Mock(id="app-1")
    monkeypatch.setattr("controllers.console.agent.chat.resolve_runtime_app", Mock(return_value=fake_app))
    list_chat_messages = Mock(return_value={"data": [], "has_more": False, "limit": 20})
    monkeypatch.setattr("controllers.console.agent.chat._list_chat_messages", list_chat_messages)
    api = AgentChatMessageApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context(f"/agent/{_AGENT_ID}/chat-messages?conversation_id={_CONVERSATION_ID}"):
        body, status = unwrap(api.get)(api, current_user=current_user, agent_id=_AGENT_ID)

    assert status == 200
    assert body == {"data": [], "has_more": False, "limit": 20}
    assert list_chat_messages.call_args.kwargs["app_model"] is fake_app
    assert list_chat_messages.call_args.kwargs["current_user"] is current_user

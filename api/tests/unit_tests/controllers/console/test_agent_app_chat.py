from inspect import unwrap
from unittest.mock import Mock

import pytest

from controllers.console import console_ns
from controllers.console.agent_app.chat import ConsoleAgentChatStopApi, build_agent_sse_response


def test_build_agent_sse_response_dispatches_inside_on_subscribe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_stream_topic_events(*, topic, idle_timeout, on_subscribe, terminal_events, as_sse):
        assert as_sse is True
        calls.append("subscribe")
        on_subscribe()
        calls.append("stream")
        yield 'data: {"event": "message_end"}\n\n'

    monkeypatch.setattr("controllers.console.agent_app.chat.stream_topic_events", fake_stream_topic_events)
    dispatch = Mock(return_value=("task-1", "agent:task-1"))

    events = list(build_agent_sse_response(topic=Mock(), dispatch=dispatch))

    assert calls == ["subscribe", "stream"]
    dispatch.assert_called_once()
    assert events == ['data: {"event": "message_end"}\n\n']


def test_console_stop_route_accepts_non_uuid_task_id() -> None:
    routes = [route for route in console_ns.resources if route.resource is ConsoleAgentChatStopApi]

    assert routes
    assert routes[0].urls == ("/agent-apps/<uuid:app_id>/chat-messages/<string:task_id>/stop",)


def test_console_stop_api_passes_non_uuid_task_id_to_service(monkeypatch: pytest.MonkeyPatch) -> None:
    stop_message = Mock()
    monkeypatch.setattr("controllers.console.agent_app.chat.AgentAppService.stop_message", stop_message)
    app_model = Mock()
    current_user = Mock()

    unwrap(ConsoleAgentChatStopApi().post)(
        ConsoleAgentChatStopApi(),
        current_user=current_user,
        app_model=app_model,
        task_id="task-non-uuid-1",
    )

    stop_message.assert_called_once_with(
        app_model=app_model,
        task_id="task-non-uuid-1",
        user=current_user,
        invoke_from="web_app",
    )

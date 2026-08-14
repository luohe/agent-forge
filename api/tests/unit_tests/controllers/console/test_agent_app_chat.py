from unittest.mock import Mock

import pytest

from controllers.console.agent_app.chat import build_agent_sse_response


def test_build_agent_sse_response_dispatches_inside_on_subscribe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_stream_topic_events(*, topic, idle_timeout, on_subscribe, terminal_events):
        calls.append("subscribe")
        on_subscribe()
        calls.append("stream")
        yield {"event": "message_end"}

    monkeypatch.setattr("controllers.console.agent_app.chat.stream_topic_events", fake_stream_topic_events)
    dispatch = Mock(return_value=("task-1", "agent:task-1"))

    events = list(build_agent_sse_response(topic=Mock(), dispatch=dispatch))

    assert calls == ["subscribe", "stream"]
    dispatch.assert_called_once()
    assert events == [{"event": "message_end"}]

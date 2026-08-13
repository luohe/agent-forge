from core.agent_sdk.event_translator import (
    MAX_OBSERVATION_SIZE,
    build_thought_records,
    extract_final_answer,
    extract_usage,
    translate_event,
)
from core.agent_sdk.types import AgentEvent


def test_translate_assistant_message_to_sse_message() -> None:
    translated = translate_event(
        AgentEvent(type="assistant_message", data={"content": "hello"}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536000,
    )

    assert translated is not None
    assert translated.event == "message"
    assert translated.data == {
        "event": "message",
        "task_id": "task-1",
        "id": "message-1",
        "conversation_id": "conversation-1",
        "answer": "hello",
        "created_at": 1723536000,
    }


def test_translate_tool_use_parses_json_string_input_to_object() -> None:
    translated = translate_event(
        AgentEvent(type="tool_use", data={"name": "Write", "input": '{"path":"hello.py"}', "position": 1}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536001,
    )

    assert translated is not None
    assert translated.event == "tool_call"
    assert translated.data["tool_input"] == {"path": "hello.py"}


def test_translate_tool_use_invalid_json_string_input_returns_empty_object() -> None:
    translated = translate_event(
        AgentEvent(type="tool_use", data={"name": "Write", "input": '{invalid json', "position": 1}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536001,
    )

    assert translated is not None
    assert translated.event == "tool_call"
    assert translated.data["tool_input"] == {}


def test_translate_thinking_to_reasoning_chunk() -> None:
    translated = translate_event(
        AgentEvent(type="thinking", data={"content": "checking files", "is_final": False}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536002,
    )

    assert translated is not None
    assert translated.event == "reasoning_chunk"
    assert translated.data["data"] == {
        "message_id": "message-1",
        "reasoning": "checking files",
        "is_final": False,
    }


def test_tool_result_observation_is_truncated() -> None:
    long_output = "x" * (MAX_OBSERVATION_SIZE + 20)
    translated = translate_event(
        AgentEvent(type="tool_result", data={"name": "Read", "output": long_output, "position": 1}),
        task_id="task-1",
        message_id="message-1",
        conversation_id="conversation-1",
        created_at=1723536003,
    )

    assert translated is not None
    assert translated.event == "tool_result"
    assert translated.data["observation"].endswith("...[truncated]")
    assert len(translated.data["observation"]) <= MAX_OBSERVATION_SIZE + len("...[truncated]")


def test_build_thought_records_pairs_tool_call_and_result() -> None:
    events = [
        AgentEvent(type="tool_use", data={"name": "Write", "input": {"path": "hello.py"}, "position": 1}),
        AgentEvent(type="tool_result", data={"name": "Write", "output": "ok", "position": 1}),
    ]

    records = build_thought_records(events, message_id="message-1", user_id="user-1", user_role="account")

    assert records == [
        {
            "message_id": "message-1",
            "position": 1,
            "thought": "",
            "tool": "Write",
            "tool_input": '{"Write": {"path": "hello.py"}}',
            "observation": '{"Write": "ok"}',
            "created_by_role": "account",
            "created_by": "user-1",
        }
    ]


def test_build_thought_records_truncates_final_serialized_observation() -> None:
    events = [
        AgentEvent(type="tool_use", data={"name": "Read", "input": {"path": "hello.py"}, "position": 1}),
        AgentEvent(
            type="tool_result",
            data={"name": "Read", "output": "x" * (MAX_OBSERVATION_SIZE + 20), "position": 1},
        ),
    ]

    records = build_thought_records(events, message_id="message-1", user_id="user-1", user_role="account")

    assert len(records) == 1
    assert isinstance(records[0]["observation"], str)
    assert len(records[0]["observation"]) <= MAX_OBSERVATION_SIZE + len("...[truncated]")
    assert records[0]["observation"].endswith("...[truncated]")


def test_extract_final_answer_and_usage() -> None:
    events = [
        AgentEvent(type="assistant_message", data={"content": "hello "}),
        AgentEvent(type="assistant_message", data={"content": "world"}),
        AgentEvent(type="session_end", data={"usage": {"input_tokens": 3, "output_tokens": 4}}),
    ]

    assert extract_final_answer(events) == "hello world"
    assert extract_usage(events).model_dump() == {
        "input_tokens": 3,
        "output_tokens": 4,
        "total_tokens": 7,
    }

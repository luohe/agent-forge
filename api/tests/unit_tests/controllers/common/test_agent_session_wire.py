from __future__ import annotations

from controllers.common.agent_session_wire import encode_session_event
from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent


def _event(event_type: str, payload: dict, *, event_id: str | None = "evt-1") -> RuntimeEvent:
    return RuntimeEvent(
        type=event_type,
        session_id="sess-1",
        run_id="run-1",
        sequence=7,
        event_id=event_id,
        payload=payload,
    )


def test_text_event_becomes_message_with_payload_flattened() -> None:
    # The front-end reads `answer` at the top level, so the payload fields must be
    # flattened out of the nested `payload` and the type renamed to `message`.
    wire = encode_session_event(_event("text", {"answer": "hi", "message_id": "m-1"}))

    assert wire["event"] == "message"
    assert wire["answer"] == "hi"
    assert wire["message_id"] == "m-1"


def test_common_envelope_is_camel_free_and_uses_sdk_uuid() -> None:
    wire = encode_session_event(_event("text", {"answer": "hi"}, event_id="evt-9"))

    assert wire["session_id"] == "sess-1"
    assert wire["run_id"] == "run-1"
    assert wire["sequence"] == 7
    # The envelope exposes the neutral event_id as `sdk_uuid` (the client's field),
    # never the raw `event_id` key.
    assert wire["sdk_uuid"] == "evt-9"
    assert "event_id" not in wire


def test_accepted_event_becomes_message_accepted() -> None:
    wire = encode_session_event(_event("accepted", {"client_message_id": "c-1"}))

    assert wire["event"] == "message_accepted"
    assert wire["client_message_id"] == "c-1"


def test_tool_event_becomes_agent_thought() -> None:
    wire = encode_session_event(_event("tool", {"kind": "tool_use", "tool_use_id": "t-1"}))

    assert wire["event"] == "agent_thought"


def test_terminal_completed_becomes_message_end() -> None:
    wire = encode_session_event(_event("terminal", {"code": "completed", "usage": {}}))

    assert wire["event"] == "message_end"


def test_terminal_failure_becomes_error() -> None:
    # Any terminal that is not a clean completion maps to the client's error event.
    wire = encode_session_event(_event("terminal", {"code": "sdk_error"}))

    assert wire["event"] == "error"


def test_system_and_interaction_required_both_map_to_system() -> None:
    assert encode_session_event(_event("system", {"system_type": "init"}))["event"] == "system"
    assert (
        encode_session_event(_event("interaction_required", {"prompt": "?"}))["event"] == "system"
    )

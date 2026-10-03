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
    message = {
        "id": "c-1",
        "role": "user",
        "content": "hello",
        "created_at": 0,
        "attachments": [{"kind": "image", "name": "photo.png", "downloadable": False}],
    }
    wire = encode_session_event(_event("accepted", {"client_message_id": "c-1", "message": message}))

    assert wire["event"] == "message_accepted"
    assert wire["client_message_id"] == "c-1"
    assert wire["message"] == message
    assert "user_message_uuid" not in wire


def test_committed_event_preserves_authoritative_message_projection() -> None:
    message = {
        "id": "user-uuid",
        "role": "user",
        "content": "hello",
        "created_at": 0,
        "attachments": [{"block_index": 3, "kind": "image", "downloadable": True}],
    }
    wire = encode_session_event(
        _event(
            "committed",
            {"client_message_id": "c-1", "message": message},
        )
    )

    assert wire["event"] == "message_committed"
    assert wire["message"] == message


def test_thinking_event_keeps_its_wire_name() -> None:
    delta = encode_session_event(_event("thinking", {"thinking": "plan", "message_id": "m-1"}))

    assert delta["event"] == "thinking"
    assert delta["thinking"] == "plan"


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


def test_system_event_maps_to_system() -> None:
    assert encode_session_event(_event("system", {"system_type": "init"}))["event"] == "system"


def test_hitl_events_map_to_their_own_wire_names() -> None:
    # interaction_required is no longer downgraded to system: it is a first-class
    # HITL event the front-end renders as an approval card (决策 3).
    required = encode_session_event(
        _event("interaction_required", {"request_id": "ir-1", "interaction_kind": "tool_permission"})
    )
    assert required["event"] == "interaction_required"
    assert required["request_id"] == "ir-1"
    assert required["interaction_kind"] == "tool_permission"

    resolved = encode_session_event(_event("interaction_resolved", {"request_id": "ir-1", "resolution": "allowed"}))
    assert resolved["event"] == "interaction_resolved"
    assert resolved["resolution"] == "allowed"

    state = encode_session_event(_event("runtime_state", {"model": "m", "permission_mode": "default"}))
    assert state["event"] == "runtime_state"
    assert state["permission_mode"] == "default"

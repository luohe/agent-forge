from __future__ import annotations

from datetime import datetime, timezone

from controllers.common.agent_session_wire import (
    _iso_utc,
    agent_session_counts_to_wire,
    agent_session_detail_to_wire,
    agent_session_group_list_to_wire,
    agent_session_group_to_wire,
    agent_session_page_to_wire,
    agent_session_summary_to_wire,
    clear_archived_to_wire,
    encode_session_event,
    new_group_from_session_to_wire,
)
from core.agent_sdk.application.session_management.contracts import (
    AgentSessionCounts,
    AgentSessionGroup,
    AgentSessionGroupList,
    AgentSessionPage,
    AgentSessionStatus,
    AgentSessionSummary,
    ClearArchivedResult,
    NewGroupFromSessionResult,
    RunStatus,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent

NOW = datetime(2026, 1, 2, 3, 4, 5)


def _summary(**overrides) -> AgentSessionSummary:
    base = dict(
        id="sess-1",
        title="hello",
        status=AgentSessionStatus.ACTIVE,
        run_status=RunStatus.IDLE,
        group_id=None,
        unread=False,
        revision=3,
        last_activity_at=NOW,
        created_at=NOW,
        updated_at=NOW,
        archived_at=None,
        auto_archived=None,
        transcript_status="available",
    )
    base.update(overrides)
    return AgentSessionSummary(**base)


def _group(**overrides) -> AgentSessionGroup:
    base = dict(
        id="grp-1",
        name="releases",
        revision=7,
        session_count=2,
        created_at=NOW,
        updated_at=NOW,
    )
    base.update(overrides)
    return AgentSessionGroup(**base)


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


# --- session-management wire shapes (§3 / §6): revision is a string, ----------
# --- datetimes are RFC 3339 UTC -----------------------------------------------


def test_iso_utc_appends_z_to_naive_utc() -> None:
    assert _iso_utc(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05Z"


def test_iso_utc_normalizes_aware_datetime_to_utc_z() -> None:
    aware = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert _iso_utc(aware) == "2026-01-02T03:04:05Z"


def test_summary_to_wire_serializes_revision_status_and_dates() -> None:
    wire = agent_session_summary_to_wire(_summary()).model_dump(mode="json")

    assert wire["revision"] == "3"
    assert wire["status"] == "active"
    assert wire["run_status"] == "idle"
    assert wire["last_activity_at"] == "2026-01-02T03:04:05Z"
    assert wire["created_at"] == "2026-01-02T03:04:05Z"
    assert wire["updated_at"] == "2026-01-02T03:04:05Z"
    assert wire["archived_at"] is None
    assert wire["transcript_status"] == "available"


def test_summary_to_wire_passes_archived_at_through() -> None:
    archived_at = datetime(2026, 2, 1, 0, 0, 0)
    wire = agent_session_summary_to_wire(_summary(archived_at=archived_at)).model_dump(mode="json")

    assert wire["archived_at"] == "2026-02-01T00:00:00Z"


def test_counts_to_wire() -> None:
    counts = AgentSessionCounts(active_count=4, ungrouped_count=2, archived_count=9)
    assert agent_session_counts_to_wire(counts).model_dump(mode="json") == {
        "active_count": 4,
        "ungrouped_count": 2,
        "archived_count": 9,
    }


def test_group_to_wire_serializes_revision_as_string() -> None:
    wire = agent_session_group_to_wire(_group()).model_dump(mode="json")

    assert wire["revision"] == "7"
    assert wire["session_count"] == 2
    assert wire["created_at"] == "2026-01-02T03:04:05Z"


def test_page_to_wire_maps_items_and_counts() -> None:
    page = AgentSessionPage(
        items=[_summary(id="sess-1")],
        next_cursor="opaque",
        has_more=True,
        counts=AgentSessionCounts(active_count=1, ungrouped_count=1, archived_count=0),
    )
    wire = agent_session_page_to_wire(page).model_dump(mode="json")

    assert wire["next_cursor"] == "opaque"
    assert wire["has_more"] is True
    assert wire["counts"]["active_count"] == 1
    assert wire["items"][0]["id"] == "sess-1"


def test_group_list_to_wire() -> None:
    groups = AgentSessionGroupList(
        items=[_group()],
        counts=AgentSessionCounts(active_count=1, ungrouped_count=0, archived_count=0),
    )
    wire = agent_session_group_list_to_wire(groups).model_dump(mode="json")

    assert wire["items"][0]["id"] == "grp-1"
    assert wire["counts"]["active_count"] == 1


def test_clear_archived_to_wire() -> None:
    wire = clear_archived_to_wire(ClearArchivedResult(deleted=3, skipped_running=1)).model_dump(mode="json")

    assert wire == {"deleted": 3, "skipped_running": 1}


def test_new_group_from_session_to_wire() -> None:
    result = NewGroupFromSessionResult(group=_group(), session=_summary())
    wire = new_group_from_session_to_wire(result).model_dump(mode="json")

    assert wire["group"]["id"] == "grp-1"
    assert wire["session"]["id"] == "sess-1"


def test_detail_to_wire_with_draft_keeps_null_session() -> None:
    wire = agent_session_detail_to_wire({"session_id": "sess-1", "session": None, "messages": []}).model_dump(
        mode="json"
    )

    assert wire == {"session_id": "sess-1", "session": None, "messages": []}


def test_detail_to_wire_with_summary() -> None:
    wire = agent_session_detail_to_wire(
        {"session_id": "sess-1", "session": _summary(), "messages": [{"role": "user", "content": "hi"}]}
    ).model_dump(mode="json")

    assert wire["session"]["id"] == "sess-1"
    assert wire["session"]["revision"] == "3"
    assert wire["messages"] == [{"role": "user", "content": "hi"}]

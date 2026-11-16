"""Contract-layer tests for the App container runtime application package.

TDD guard for Task 2 of the Claude Agent SDK client migration. These tests lock
the wire shapes that downstream Tasks 3-15 depend on and enforce the hard
replaceability boundary: the pure application contracts/ports must never import
``claude_agent_sdk`` or ``docker`` (authoritative source:
``docs/action/需求开发/05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md``
§2 / §3.4 / §6).
"""

from __future__ import annotations

import importlib
import json
import pathlib
import re

import pytest

# ---------------------------------------------------------------------------
# Mandatory tests (plan Step 1 — kept semantically verbatim).
# ---------------------------------------------------------------------------


def test_sse_event_public_fields_and_json():
    from core.agent_sdk.application.contracts import SseEvent

    e = SseEvent(
        event="message",
        session_id="s",
        sdk_session_id=None,
        run_id="r",
        sequence=1,
        sdk_uuid="u",
        payload={"answer": "hi"},
    )
    d = e.to_wire()
    assert {"event", "session_id", "run_id", "sequence", "sdk_uuid"} <= set(d)
    assert json.loads(json.dumps(d))["answer"] == "hi"


def test_app_runtime_is_protocol_without_docker_import():
    import core.agent_sdk.application.app_runtime as m

    assert "docker" not in getattr(m, "__dict__", {})


# ---------------------------------------------------------------------------
# SseEvent — envelope flattening details.
# ---------------------------------------------------------------------------


def test_sse_event_to_wire_is_single_level_with_all_public_fields():
    from core.agent_sdk.application.contracts import SseEvent

    e = SseEvent(
        event="error",
        session_id="s",
        sdk_session_id="sdk-1",
        run_id="r",
        sequence=9,
        sdk_uuid=None,
        payload={"status": 499, "code": "agent_stopped"},
    )
    d = e.to_wire()

    # All five public fields (§3.4) plus the event name are flattened alongside payload.
    assert d["event"] == "error"
    assert d["session_id"] == "s"
    assert d["sdk_session_id"] == "sdk-1"
    assert d["run_id"] == "r"
    assert d["sequence"] == 9
    assert d["sdk_uuid"] is None
    assert d["status"] == 499
    assert d["code"] == "agent_stopped"
    # Single-level dict: no nested "payload" key leaks to the wire.
    assert "payload" not in d


def test_sse_event_envelope_wins_over_payload_collision():
    from core.agent_sdk.application.contracts import SseEvent

    e = SseEvent(
        event="message",
        session_id="s",
        sdk_session_id=None,
        run_id="r",
        sequence=2,
        sdk_uuid="u",
        payload={"event": "spoofed", "answer": "hi"},
    )
    d = e.to_wire()
    # A colliding payload key must never overwrite the envelope event name.
    assert d["event"] == "message"
    assert d["answer"] == "hi"


@pytest.mark.parametrize(
    "event_name",
    ["message_accepted", "message", "agent_thought", "message_end", "error"],
)
def test_sse_event_accepts_all_five_event_names(event_name: str):
    from core.agent_sdk.application.contracts import SseEvent

    e = SseEvent(
        event=event_name,
        session_id="s",
        sdk_session_id=None,
        run_id=None,
        sequence=0,
        sdk_uuid=None,
        payload={},
    )
    assert e.to_wire()["event"] == event_name


def test_sse_event_rejects_unknown_event_name():
    from pydantic import ValidationError

    from core.agent_sdk.application.contracts import SseEvent

    with pytest.raises(ValidationError):
        SseEvent(
            event="not_an_event",
            session_id="s",
            sdk_session_id=None,
            run_id=None,
            sequence=0,
            sdk_uuid=None,
            payload={},
        )


# ---------------------------------------------------------------------------
# SessionMessageView (§6).
# ---------------------------------------------------------------------------


def test_session_message_view_fields_and_json_round_trip():
    from core.agent_sdk.application.contracts import SessionMessageView

    view = SessionMessageView(
        id="sdk-uuid-1",
        role="assistant",
        content="hello",
        run_id="r-1",
        tool_events=[{"tool_use_id": "t-1", "name": "Read"}],
    )
    dumped = view.model_dump()
    assert set(dumped) == {
        "id",
        "role",
        "content",
        "created_at",
        "run_id",
        "tool_events",
        "attachments",
        "info",
        "synthetic",
    }
    assert dumped["attachments"] == []
    assert dumped["info"] == []
    restored = json.loads(json.dumps(dumped))
    assert restored["role"] == "assistant"
    assert restored["tool_events"][0]["tool_use_id"] == "t-1"


def test_session_message_view_run_id_optional_and_tool_events_default_empty():
    from core.agent_sdk.application.contracts import SessionMessageView

    view = SessionMessageView(id="m-1", role="user", content="hi")
    assert view.run_id is None
    assert view.tool_events == []


# ---------------------------------------------------------------------------
# SendMessageCommand / StopCommand (§3.1 / §5 body).
# ---------------------------------------------------------------------------


def test_send_message_command_fields():
    from core.agent_sdk.application.contracts import FileRef, SendMessageCommand

    cmd = SendMessageCommand(
        client_message_id="550e8400-e29b-41d4-a716-446655440000",
        text="分析这个文件",
        files=[FileRef(path="uploads/report.pdf", name="report.pdf")],
    )
    assert cmd.client_message_id == "550e8400-e29b-41d4-a716-446655440000"
    assert cmd.text == "分析这个文件"
    assert cmd.files[0].path == "uploads/report.pdf"
    assert cmd.files[0].name == "report.pdf"
    # JSON-serializable round trip.
    assert json.loads(cmd.model_dump_json())["files"][0]["name"] == "report.pdf"


def test_send_message_command_defaults_empty_text_and_files():
    from core.agent_sdk.application.contracts import SendMessageCommand

    cmd = SendMessageCommand(client_message_id="c-1")
    assert cmd.text == ""
    assert cmd.files == []


def test_stop_command_field():
    from core.agent_sdk.application.contracts import StopCommand

    cmd = StopCommand(client_message_id="c-2")
    assert cmd.client_message_id == "c-2"


def test_commands_forbid_extra_fields():
    from pydantic import ValidationError

    from core.agent_sdk.application.contracts import StopCommand

    with pytest.raises(ValidationError):
        StopCommand(client_message_id="c-3", unexpected="x")


# ---------------------------------------------------------------------------
# RuntimeRef / RuntimeStatus — backend-agnostic (no Docker-specific fields).
# ---------------------------------------------------------------------------


def test_runtime_ref_is_backend_agnostic():
    from core.agent_sdk.application.contracts import RuntimeRef

    ref = RuntimeRef(runtime_backend="docker", runtime_id="abc123")
    fields = set(ref.model_dump())
    assert fields == {"runtime_backend", "runtime_id"}
    # No Docker-specific leakage into the generic reference.
    assert "container_id" not in fields
    assert "image" not in fields


def test_runtime_status_carries_state_and_metadata():
    from core.agent_sdk.application.contracts import RuntimeStatus

    status = RuntimeStatus(runtime_id="abc123", running=True, healthy=True, endpoint="127.0.0.1:49321")
    dumped = status.model_dump()
    assert dumped["running"] is True
    assert dumped["healthy"] is True
    assert dumped["endpoint"] == "127.0.0.1:49321"
    assert json.loads(json.dumps(dumped))["runtime_id"] == "abc123"


def test_runtime_status_defaults_for_absent_container():
    from core.agent_sdk.application.contracts import RuntimeStatus

    status = RuntimeStatus(runtime_id="abc123", running=False)
    assert status.healthy is None
    assert status.endpoint is None
    assert status.detail == {}


# ---------------------------------------------------------------------------
# AppRuntime Protocol (app_runtime.py) — structural typing, not ABC.
# ---------------------------------------------------------------------------


def test_app_runtime_is_a_protocol_with_lifecycle_methods():
    from core.agent_sdk.application.app_runtime import AppRuntime

    assert getattr(AppRuntime, "_is_protocol", False) is True
    for method in ("ensure_instance", "start", "stop", "inspect", "destroy"):
        assert hasattr(AppRuntime, method)


def test_app_runtime_re_exported_from_ports():
    from core.agent_sdk.application.app_runtime import AppRuntime as FromModule
    from core.agent_sdk.application.ports import AppRuntime as FromPorts

    assert FromPorts is FromModule


# ---------------------------------------------------------------------------
# New exceptions inherit the existing AgentSDKError base.
# ---------------------------------------------------------------------------


def test_new_exceptions_inherit_agent_sdk_error():
    from core.agent_sdk.exceptions import (
        AccessRevoked,
        AgentSDKError,
        AppInstanceMaintenance,
        AppInstanceUnavailable,
        SessionIncompatible,
    )

    for exc in (AppInstanceUnavailable, AppInstanceMaintenance, SessionIncompatible, AccessRevoked):
        assert issubclass(exc, AgentSDKError)


def test_existing_exceptions_are_preserved():
    from core.agent_sdk.exceptions import AdapterError, AgentConfigError, CredentialNotFoundError

    # Regression guard: appending new exceptions must not remove existing ones.
    assert AgentConfigError.__name__ == "AgentConfigError"
    assert AdapterError.__name__ == "AdapterError"
    assert CredentialNotFoundError.__name__ == "CredentialNotFoundError"


def test_instance_error_wire_codes_match_contract():
    from core.agent_sdk.exceptions import (
        AccessRevoked,
        AppInstanceMaintenance,
        AppInstanceUnavailable,
        SessionIncompatible,
    )

    # §3.3 error-code table.
    assert AppInstanceUnavailable.code == "app_instance_unavailable"
    assert AppInstanceMaintenance.code == "app_instance_maintenance"
    assert SessionIncompatible.code == "session_incompatible"
    assert AccessRevoked.code == "access_revoked"


# ---------------------------------------------------------------------------
# Hard boundary: no claude_agent_sdk / docker import anywhere in the pure layer.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module_name", ["contracts", "ports", "app_runtime"])
def test_pure_layer_imports_no_sdk_or_docker(module_name: str):
    module = importlib.import_module(f"core.agent_sdk.application.{module_name}")
    source = pathlib.Path(module.__file__).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:import|from)\s+claude_agent_sdk", source, re.MULTILINE)
    assert not re.search(r"^\s*(?:import|from)\s+docker(?:\b|\.)", source, re.MULTILINE)
    # Also assert the bound-name form the mandatory docker test relies on.
    assert "claude_agent_sdk" not in getattr(module, "__dict__", {})
    assert "docker" not in getattr(module, "__dict__", {})

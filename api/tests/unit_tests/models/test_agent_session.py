import json
from dataclasses import FrozenInstanceError, asdict
from typing import get_type_hints

import pytest
from sqlalchemy import BigInteger, inspect

from core.agent_sdk.application.contracts import (
    FileReference,
    RuntimeEvent,
    SessionLease,
    SessionMessageView,
    StopCommand,
    TrustedSessionContext,
    UserMessageCommand,
)
from models.agent_session import AgentSession, OwnerType, SessionStatus


def test_agent_session_keeps_only_session_metadata():
    columns = {column.key for column in inspect(AgentSession).columns}
    assert {"prompt", "answer", "transcript", "file_content", "content_hash"}.isdisjoint(columns)
    assert {"id", "sdk_session_id", "tenant_id", "owner_id", "agent_id", "app_id"} <= columns
    assert {"owner_generation", "input_cursor", "last_input_sequence", "last_output_sequence"} <= columns
    assert AgentSession.status.default.arg == SessionStatus.IDLE.value
    assert isinstance(AgentSession.owner_generation.type, BigInteger)
    assert isinstance(AgentSession.last_input_sequence.type, BigInteger)
    assert isinstance(AgentSession.last_output_sequence.type, BigInteger)
    assert AgentSession.sdk_session_id.nullable
    assert not AgentSession.storage_prefix.nullable


def test_agent_session_defines_scope_and_runtime_indexes():
    indexes = {index.name: index for index in AgentSession.__table__.indexes}
    scope_index = indexes["agent_session_tenant_owner_agent_app_idx"]
    assert [column.name for column in scope_index.columns] == [
        "tenant_id",
        "owner_type",
        "owner_id",
        "agent_id",
        "app_id",
        "deleted_at",
    ]
    assert [column.name for column in indexes["agent_session_owner_heartbeat_idx"].columns] == [
        "status",
        "owner_heartbeat_at",
    ]
    assert indexes["agent_session_sdk_session_id_unique"].unique


def test_input_command_wire_discriminators_and_file_protocol_are_frozen():
    file_reference = FileReference("file-1", "notes.txt", "uploads/notes.txt")
    command = UserMessageCommand("1", 1, "client-1", "review", (file_reference,))
    stop = StopCommand("1", 2, "client-2")

    assert isinstance(command, UserMessageCommand | StopCommand)
    assert isinstance(stop, UserMessageCommand | StopCommand)
    assert command.type == "user_message"
    assert stop.type == "stop"
    assert file_reference.type == "document"
    assert file_reference.transfer_method == "local_file"
    with pytest.raises(FrozenInstanceError):
        command.sequence = 3


def test_runtime_event_has_complete_json_serializable_envelope():
    event = RuntimeEvent("1", "message", "session-1", "sdk-1", "run-1", 3, 4, None, {"text": "answer"})

    assert get_type_hints(RuntimeEvent)["payload"] == dict[str, object]
    assert type(event.payload) is dict
    assert event.contract_version == "1"
    assert event.event == "message"
    assert event.session_id == "session-1"
    assert event.sdk_session_id == "sdk-1"
    assert event.run_id == "run-1"
    assert event.owner_generation == 3
    assert event.sequence == 4
    assert event.sdk_uuid is None
    assert event.payload == {"text": "answer"}
    assert json.loads(json.dumps(asdict(event))) == asdict(event)
    with pytest.raises(FrozenInstanceError):
        event.sequence = 5


def test_remaining_application_contracts_are_frozen_values():
    lease = SessionLease("session-1", "worker-1", 3, "10-0")
    context = TrustedSessionContext(
        "session-1", "sdk-1", "tenant-1", OwnerType.ACCOUNT.value, "owner-1", "agent-1", "app-1", "prefix"
    )
    message = SessionMessageView("message-1", "assistant", "answer", (), 1)

    assert lease.owner_generation == 3
    assert context.owner_type == OwnerType.ACCOUNT.value
    assert message.text == "answer"
    with pytest.raises(FrozenInstanceError):
        lease.worker_id = "worker-2"

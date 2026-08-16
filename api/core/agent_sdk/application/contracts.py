from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal


@dataclass(frozen=True)
class FileReference:
    upload_file_id: str
    name: str
    workspace_path: str
    type: Literal["document"] = "document"
    transfer_method: Literal["local_file"] = "local_file"


@dataclass(frozen=True)
class UserMessageCommand:
    contract_version: Literal["1"]
    sequence: int
    client_message_id: str
    text: str
    files: tuple[FileReference, ...]
    type: Literal["user_message"] = "user_message"


@dataclass(frozen=True)
class StopCommand:
    contract_version: Literal["1"]
    sequence: int
    client_message_id: str
    type: Literal["stop"] = "stop"


InputCommand = UserMessageCommand | StopCommand


@dataclass(frozen=True)
class SessionLease:
    session_id: str
    worker_id: str
    owner_generation: int
    input_cursor: str


@dataclass(frozen=True)
class TrustedSessionContext:
    session_id: str
    sdk_session_id: str | None
    tenant_id: str
    owner_type: Literal["account", "end_user"]
    owner_id: str
    agent_id: str
    app_id: str
    storage_prefix: str


@dataclass(frozen=True)
class RuntimeEvent:
    contract_version: Literal["1"]
    event: Literal["message", "message_end", "error", "agent_thought"]
    session_id: str
    sdk_session_id: str | None
    run_id: str
    owner_generation: int
    sequence: int
    sdk_uuid: str | None
    payload: Mapping[str, object]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


@dataclass(frozen=True)
class SessionMessageView:
    message_id: str
    role: Literal["user", "assistant"]
    text: str
    files: tuple[FileReference, ...]
    created_at: int | None

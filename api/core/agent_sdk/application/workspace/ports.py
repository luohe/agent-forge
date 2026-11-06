from __future__ import annotations

from typing import Any, Protocol

from core.agent_sdk.application.session_runtime.contracts import InstanceBinding, RuntimeInstanceKey
from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspaceRawFile,
    WriteFileCommand,
)


class WorkspaceGateway(Protocol):
    def list_dir(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        cursor: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]: ...
    def read_file(self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int) -> dict[str, Any]: ...
    def read_file_raw(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        if_none_match: str | None = None,
    ) -> WorkspaceRawFile: ...
    def write_file(
        self, key: RuntimeInstanceKey, command: WriteFileCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def upload_file(
        self, key: RuntimeInstanceKey, command: WriteFileCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def delete_file(
        self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def create_directory(
        self, key: RuntimeInstanceKey, command: CreateDirectoryCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def delete_directory(
        self, key: RuntimeInstanceKey, command: DeleteDirectoryCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def rename(
        self, key: RuntimeInstanceKey, command: RenameCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...
    def move(
        self, key: RuntimeInstanceKey, command: MoveCommand, *, instance_id: str, generation: int
    ) -> dict[str, Any]: ...


class WorkspaceGatewayFactory(Protocol):
    def for_node(self, trusted_node_id: str) -> WorkspaceGateway: ...


class WorkspaceInstancePort(Protocol):
    def resolve(self, identity: Any) -> InstanceBinding | None: ...
    def request_provision(self, identity: Any) -> None: ...


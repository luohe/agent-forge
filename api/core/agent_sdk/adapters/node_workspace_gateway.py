from __future__ import annotations

import httpx

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.agent_sdk.application.session_runtime.errors import InstanceInitializing, InstanceUnavailable
from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspaceRawFile,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceEntryTypeConflict,
    WorkspaceFileTooLarge,
    WorkspaceInvalidPath,
    WorkspaceIOConflict,
    WorkspaceOperationTooLarge,
    WorkspaceOperationUnsupported,
    WorkspaceRevisionConflict,
)


class NodeWorkspaceGateway:
    def __init__(self, client: NodeAgentClient) -> None:
        self._client = client

    def list_dir(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        cursor: str | None = None,
        limit: int = 200,
    ):
        return self._call(
            lambda: self._client.list_workspace_entries(
                key,
                path,
                instance_id=instance_id,
                generation=generation,
                cursor=cursor,
                limit=limit,
            )
        )

    def read_file(self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.read_workspace_file(key, path, instance_id=instance_id, generation=generation)
        )

    def read_file_raw(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        if_none_match: str | None = None,
    ) -> WorkspaceRawFile:
        response = self._call(
            lambda: self._client.read_workspace_file_raw(
                key,
                path,
                instance_id=instance_id,
                generation=generation,
                if_none_match=if_none_match,
            )
        )
        revision = response.headers.get("etag", "").strip('"')
        return WorkspaceRawFile(
            content=None if response.status_code == 304 else response.content,
            media_type=response.headers.get("content-type", "application/octet-stream").partition(";")[0],
            revision=revision,
            content_disposition=response.headers.get("content-disposition"),
            not_modified=response.status_code == 304,
        )

    def write_file(self, key: RuntimeInstanceKey, command: WriteFileCommand, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.write_workspace_file(
                key,
                command.path.value,
                command.content.decode(),
                instance_id=instance_id,
                generation=generation,
                create_only=command.create_only,
                expected_revision=command.expected_revision,
            )
        )

    def upload_file(self, key: RuntimeInstanceKey, command: WriteFileCommand, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.upload_workspace_file(
                key,
                command.path.value,
                command.path.parts[-1],
                command.content,
                instance_id=instance_id,
                generation=generation,
            )
        )

    def create_directory(
        self, key: RuntimeInstanceKey, command: CreateDirectoryCommand, *, instance_id: str, generation: int
    ):
        return self._call(
            lambda: self._client.create_workspace_directory(
                key,
                command.path.value,
                instance_id=instance_id,
                generation=generation,
                parents=command.parents,
            )
        )

    def delete_file(self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.delete_workspace_file(key, path, instance_id=instance_id, generation=generation)
        )

    def delete_directory(
        self, key: RuntimeInstanceKey, command: DeleteDirectoryCommand, *, instance_id: str, generation: int
    ):
        return self._call(
            lambda: self._client.delete_workspace_directory(
                key,
                command.path.value,
                instance_id=instance_id,
                generation=generation,
                recursive=command.recursive,
            )
        )

    def rename(self, key: RuntimeInstanceKey, command: RenameCommand, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.rename_workspace_entry(
                key,
                command.source.value,
                command.new_name,
                instance_id=instance_id,
                generation=generation,
                overwrite=command.overwrite,
            )
        )

    def move(self, key: RuntimeInstanceKey, command: MoveCommand, *, instance_id: str, generation: int):
        return self._call(
            lambda: self._client.move_workspace_entry(
                key,
                command.source.value,
                command.destination.value,
                instance_id=instance_id,
                generation=generation,
                overwrite=command.overwrite,
            )
        )

    @staticmethod
    def _call(operation):
        try:
            return operation()
        except httpx.RequestError as error:
            raise InstanceUnavailable("workspace node is unreachable") from error
        except httpx.HTTPStatusError as error:
            code = NodeWorkspaceGateway._error_code(error)
            mappings = {
                "workspace_invalid_path": WorkspaceInvalidPath,
                "workspace_entry_not_found": WorkspaceEntryNotFound,
                "workspace_entry_exists": WorkspaceDestinationExists,
                "workspace_directory_not_empty": WorkspaceDirectoryNotEmpty,
                "workspace_entry_type_conflict": WorkspaceEntryTypeConflict,
                "workspace_io_conflict": WorkspaceIOConflict,
                "workspace_operation_too_large": WorkspaceOperationTooLarge,
                "workspace_file_too_large": WorkspaceFileTooLarge,
                "workspace_operation_unsupported": WorkspaceOperationUnsupported,
                "workspace_revision_conflict": WorkspaceRevisionConflict,
            }
            if code == "stale_runtime_instance":
                raise InstanceInitializing("workspace instance generation changed") from error
            exception = mappings.get(code)
            if exception is not None:
                raise exception(code) from error
            raise

    @staticmethod
    def _error_code(error: httpx.HTTPStatusError) -> str | None:
        try:
            payload = error.response.json()
        except (TypeError, ValueError):
            return None
        code = payload.get("code") if isinstance(payload, dict) else None
        return code if isinstance(code, str) else None

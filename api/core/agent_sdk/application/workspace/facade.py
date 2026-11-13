from __future__ import annotations

from typing import Any

from core.agent_sdk.application.session_runtime.contracts import RuntimeRequest
from core.agent_sdk.application.session_runtime.errors import (
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
)
from core.agent_sdk.application.session_runtime.ports import RuntimeIdentityConfigResolver
from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspacePath,
    WorkspaceRawFile,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.ports import (
    WorkspaceGateway,
    WorkspaceGatewayFactory,
    WorkspaceInstancePort,
)

_SERVICEABLE_STATUSES = frozenset({"ready", "running", "stopped"})


class AgentWorkspaceFacade:
    def __init__(
        self,
        *,
        resolver: RuntimeIdentityConfigResolver,
        instances: WorkspaceInstancePort,
        gateways: WorkspaceGatewayFactory,
    ) -> None:
        self._resolver = resolver
        self._instances = instances
        self._gateways = gateways

    def capabilities(self, request: RuntimeRequest, *, file_max_bytes: int) -> dict[str, int]:
        self._resolver.resolve(request)
        return {"file_max_bytes": file_max_bytes}

    def list_dir(
        self,
        request: RuntimeRequest,
        path: WorkspacePath,
        *,
        cursor: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=True)
        return gateway.list_dir(
            instance.key,
            path.value,
            instance_id=instance.instance_id,
            generation=instance.generation,
            cursor=cursor,
            limit=limit,
        )

    def read_file(self, request: RuntimeRequest, path: WorkspacePath) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=True)
        return gateway.read_file(
            instance.key, path.value, instance_id=instance.instance_id, generation=instance.generation
        )

    def read_file_raw(
        self, request: RuntimeRequest, path: WorkspacePath, *, if_none_match: str | None = None
    ) -> WorkspaceRawFile:
        instance, gateway = self._resolve(request, allow_maintenance=True)
        return gateway.read_file_raw(
            instance.key,
            path.value,
            instance_id=instance.instance_id,
            generation=instance.generation,
            if_none_match=if_none_match,
        )

    def write_file(self, request: RuntimeRequest, command: WriteFileCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=False)
        return gateway.write_file(
            instance.key, command, instance_id=instance.instance_id, generation=instance.generation
        )

    def upload_file(self, request: RuntimeRequest, command: WriteFileCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=False)
        return gateway.upload_file(
            instance.key, command, instance_id=instance.instance_id, generation=instance.generation
        )

    def delete_file(self, request: RuntimeRequest, path: WorkspacePath) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=True)
        return gateway.delete_file(
            instance.key, path.value, instance_id=instance.instance_id, generation=instance.generation
        )

    def create_directory(self, request: RuntimeRequest, command: CreateDirectoryCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=False)
        return gateway.create_directory(
            instance.key, command, instance_id=instance.instance_id, generation=instance.generation
        )

    def delete_directory(self, request: RuntimeRequest, command: DeleteDirectoryCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=True)
        return gateway.delete_directory(
            instance.key, command, instance_id=instance.instance_id, generation=instance.generation
        )

    def rename(self, request: RuntimeRequest, command: RenameCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=False)
        return gateway.rename(instance.key, command, instance_id=instance.instance_id, generation=instance.generation)

    def move(self, request: RuntimeRequest, command: MoveCommand) -> dict[str, Any]:
        instance, gateway = self._resolve(request, allow_maintenance=False)
        return gateway.move(instance.key, command, instance_id=instance.instance_id, generation=instance.generation)

    def _resolve(self, request: RuntimeRequest, *, allow_maintenance: bool) -> tuple[Any, WorkspaceGateway]:
        identity = self._resolver.resolve(request)
        instance = self._instances.resolve(identity)
        if instance is None:
            self._instances.request_provision(identity)
            raise InstanceInitializing("workspace instance is being provisioned")
        if instance.status == "maintenance":
            if not allow_maintenance:
                raise InstanceMaintenance("workspace is read-only during maintenance")
        elif instance.status == "unavailable":
            if instance.fault_code:
                raise InstanceConfigFault(f"workspace instance has a terminal fault: {instance.fault_code}")
            raise InstanceUnavailable("workspace node is unavailable")
        elif instance.status == "deleting":
            raise InstanceUnavailable("workspace node is unavailable")
        elif instance.status == "initializing":
            raise InstanceInitializing("workspace instance is still initializing")
        elif instance.status not in _SERVICEABLE_STATUSES:
            raise InstanceUnavailable("workspace instance cannot serve requests")
        if not instance.node_id:
            raise InstanceUnavailable("workspace node is unavailable")
        return instance, self._gateways.for_node(instance.node_id)

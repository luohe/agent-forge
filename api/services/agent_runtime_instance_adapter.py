"""Outer adapter for Agent App instance state and lifecycle dispatch."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.session_runtime.contracts import (
    InstanceBinding,
    ResolvedRuntimeIdentity,
    RuntimeRole,
)
from models.agent_app_instance import AppInstanceStatus


class AgentRuntimeInstanceAdapter:
    def __init__(
        self,
        *,
        service: Any,
        provision: Callable[[str, RuntimeRole], None],
        rebuild: Callable[[str, RuntimeRole], None],
    ) -> None:
        self._service = service
        self._provision = provision
        self._rebuild = rebuild

    def resolve(self, identity: ResolvedRuntimeIdentity) -> InstanceBinding | None:
        resolved = self._service.get_instance(
            identity.app_id,
            runtime_role=identity.config_identity.role,
            tenant_id=identity.tenant_id,
        )
        if resolved is None:
            return None
        status = "maintenance" if self._service.is_app_in_maintenance(identity.app_id) else str(resolved.status)
        return InstanceBinding(
            instance_id=resolved.instance_id,
            app_id=resolved.app_id,
            tenant_id=resolved.tenant_id,
            role=resolved.runtime_role,
            node_id=resolved.node_id,
            status=status,
            generation=resolved.generation,
            applied_config_source_kind=resolved.applied_config_source_kind,
            applied_config_source_id=resolved.applied_config_source_id,
            applied_config_fingerprint=resolved.applied_config_fingerprint,
            local_data_path=resolved.local_data_path,
            fault_code=resolved.fault_code,
        )

    def request_provision(self, identity: ResolvedRuntimeIdentity) -> None:
        if self._service.is_app_in_maintenance(identity.app_id):
            return
        self._provision(identity.app_id, identity.config_identity.role)

    def request_rebuild(self, identity: ResolvedRuntimeIdentity) -> None:
        if self._service.is_app_in_maintenance(identity.app_id):
            return
        self._rebuild(identity.app_id, identity.config_identity.role)

    def mark_unavailable(self, instance: InstanceBinding) -> bool:
        return self._service.transition(
            instance.app_id,
            AppInstanceStatus.UNAVAILABLE,
            runtime_role=instance.role,
            instance_id=instance.instance_id,
            generation=instance.generation,
        )

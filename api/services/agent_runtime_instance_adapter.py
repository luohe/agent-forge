"""Outer adapter for Agent App instance state and lifecycle dispatch."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.session_runtime.contracts import (
    InstanceBinding,
    ResolvedRuntimeIdentity,
)
from models.agent_app_instance import AppInstanceStatus


class AgentRuntimeInstanceAdapter:
    def __init__(
        self,
        *,
        service: Any,
        provision: Callable[[str], None],
        rebuild: Callable[[str], None],
    ) -> None:
        self._service = service
        self._provision = provision
        self._rebuild = rebuild

    def resolve(self, identity: ResolvedRuntimeIdentity) -> InstanceBinding | None:
        resolved = self._service.get_instance(identity.app_id)
        if resolved is None or resolved.tenant_id != identity.tenant_id:
            return None
        return InstanceBinding(
            app_id=resolved.app_id,
            tenant_id=resolved.tenant_id,
            node_id=resolved.node_id,
            status=str(resolved.status),
            generation=resolved.generation,
        )

    def request_provision(self, identity: ResolvedRuntimeIdentity) -> None:
        self._provision(identity.app_id)

    def request_rebuild(self, identity: ResolvedRuntimeIdentity) -> None:
        self._rebuild(identity.app_id)

    def mark_unavailable(self, instance: InstanceBinding) -> bool:
        return self._service.transition(
            instance.app_id,
            AppInstanceStatus.UNAVAILABLE,
            generation=instance.generation,
        )

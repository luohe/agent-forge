"""Application-owned ports for Agent Session Runtime use cases."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    InstanceBinding,
    OwnedSession,
    ResolvedRuntimeIdentity,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeStreamItem,
    SessionSummary,
    StopTarget,
)


class RuntimeIdentityConfigResolver(Protocol):
    def resolve(self, request: RuntimeRequest) -> ResolvedRuntimeIdentity: ...


class SessionOwnershipPort(Protocol):
    def create(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal) -> OwnedSession: ...
    def require(
        self,
        identity: ResolvedRuntimeIdentity,
        principal: RuntimePrincipal,
        session_id: str,
    ) -> OwnedSession: ...
    def list(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal) -> list[OwnedSession]: ...


class InstanceRuntimePort(Protocol):
    def resolve(self, identity: ResolvedRuntimeIdentity) -> InstanceBinding | None: ...
    def request_provision(self, identity: ResolvedRuntimeIdentity) -> None: ...
    def request_rebuild(self, identity: ResolvedRuntimeIdentity) -> None: ...
    def mark_unavailable(self, instance: InstanceBinding) -> bool: ...


class EventSubscription(Protocol):
    """An already-open runtime event stream that must be closed after use."""

    def __iter__(self) -> Iterator[RuntimeStreamItem]: ...
    def close(self) -> None: ...


class SessionGateway(Protocol):
    def send(self, app_id: str, session_id: str, runtime_input: RuntimeInput) -> CommandAck | dict[str, Any]: ...
    def subscribe(self, app_id: str, session_id: str) -> EventSubscription: ...
    def stop(self, app_id: str, target: StopTarget) -> CommandAck | dict[str, Any]: ...
    def list_sessions(self, app_id: str) -> list[SessionSummary | dict[str, Any]]: ...
    def history(self, app_id: str, session_id: str) -> list[dict[str, Any]]: ...
    def upload(self, app_id: str, filename: str, content: bytes) -> dict[str, Any]: ...


class SessionGatewayFactory(Protocol):
    def for_node(self, trusted_node_id: str) -> SessionGateway: ...

"""Application-owned ports for Agent Session Runtime use cases."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol

from core.agent_sdk.application.attachments.content import AttachmentContent
from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    InstanceBinding,
    OwnedSession,
    ResolvedRuntimeIdentity,
    RuntimeInput,
    RuntimeInstanceKey,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeStreamItem,
    SessionSummary,
    StopTarget,
)
from core.agent_sdk.permission_modes import SessionPermissionMode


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


class AppEventSubscription(Protocol):
    """An already-open app-scoped invalidation stream (raw SSE frames, no parsing).

    Yields whole ``data: ...\\n\\n`` / ``: ping\\n\\n`` frames verbatim — the
    Console relays them as a two-level byte passthrough (contract §5.1).
    """

    def __iter__(self) -> Iterator[str]: ...
    def close(self) -> None: ...


class RunExecution(EventSubscription, Protocol):
    """An atomic Run with its synchronously assigned identity and finite event stream."""

    @property
    def run_id(self) -> str: ...


class SessionGateway(Protocol):
    def execute_run(self, key: RuntimeInstanceKey, session_id: str, runtime_input: RuntimeInput) -> RunExecution: ...

    def send(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        runtime_input: RuntimeInput,
        *,
        instance_id: str,
        generation: int,
        tenant_id: str,
    ) -> CommandAck | dict[str, Any]: ...
    def subscribe(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        *,
        actor_type: str | None = None,
        actor_id: str | None = None,
    ) -> EventSubscription: ...
    def subscribe_app_events(self, key: RuntimeInstanceKey) -> AppEventSubscription: ...
    def stop(
        self, key: RuntimeInstanceKey, target: StopTarget, *, client_message_id: str
    ) -> CommandAck | dict[str, Any]: ...
    def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> dict[str, Any]: ...
    def set_permission_mode(
        self, key: RuntimeInstanceKey, session_id: str, mode: SessionPermissionMode, *, client_request_id: str
    ) -> dict[str, Any]: ...
    def set_model(
        self, key: RuntimeInstanceKey, session_id: str, model: str | None, *, client_request_id: str
    ) -> dict[str, Any]: ...
    def list_sessions(self, key: RuntimeInstanceKey) -> list[SessionSummary | dict[str, Any]]: ...
    def history(self, key: RuntimeInstanceKey, session_id: str) -> list[dict[str, Any]]: ...
    def attachment_content(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        instance_id: str,
        generation: int,
        download: bool,
    ) -> AttachmentContent: ...
    def upload(
        self,
        key: RuntimeInstanceKey,
        filename: str,
        content: bytes,
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]: ...


class SessionGatewayFactory(Protocol):
    def for_node(self, trusted_node_id: str) -> SessionGateway: ...


class TakeoverRegistry(Protocol):
    """Tracks the current takeover holder of a session (决策 4).

    The takeover holder is the principal that most recently sent a message on a
    session; only they may answer that session's interactions or issue runtime
    control commands. Implementations are backed by short-lived shared state
    (Redis) so the gate survives across control-plane processes. This is an
    activity-follows gate, NOT user-level session isolation — a peer who can send
    to the session can take it over (Published 已知边界).
    """

    def record(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal, session_id: str) -> None:
        """Mark ``principal`` as the current takeover holder of the session."""
        ...

    def is_holder(self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal, session_id: str) -> bool:
        """Whether ``principal`` currently holds takeover of the session.

        A session with no recorded holder yet (first control before any send)
        returns False, so the caller surfaces "authority transferred" rather than
        letting an unestablished holder act.
        """
        ...


class SessionLifecycleGate(Protocol):
    """Optional management-plane hooks the runtime facade projects to the Catalog.

    Wired in so run entry points (send/execute_run) gate on the durable Catalog
    lifecycle — refuse ``deleting``, insert the Catalog row on the first message —
    and successful activity is projected back (``sync_activity``). ``None`` keeps
    the legacy behavior (no Catalog) byte-for-byte.
    """

    def ensure_send(
        self,
        identity: ResolvedRuntimeIdentity,
        principal: RuntimePrincipal,
        session_id: str,
        *,
        group_id: str | None = None,
        agent_id: str | None = None,
        first_message_text: str | None = None,
    ) -> None: ...

    def sync_activity(
        self,
        identity: ResolvedRuntimeIdentity,
        session_id: str,
        *,
        event_time: Any,
        auto_title: str | None = None,
        transcript_status: str | None = None,
    ) -> None: ...

    def mark_unread(
        self,
        identity: ResolvedRuntimeIdentity,
        session_id: str,
    ) -> None:
        """Server-initiated unread set when a run ends (no user actor/revision).

        Best-effort: a Catalog fault must never break a live message stream.
        """
        ...


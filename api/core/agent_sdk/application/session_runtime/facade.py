"""Shared use cases for Preview and Published Agent sessions."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from typing import Any

from core.agent_sdk.application.attachments.content import AttachmentContent
from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    InstanceBinding,
    ResolvedRuntimeIdentity,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeStreamItem,
    SessionDetail,
    SessionSummary,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    ApprovalAuthorityTransferred,
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeContainerGone,
    RuntimeControlRejected,
    UnsupportedAttachment,
)
from core.agent_sdk.application.session_runtime.ports import (
    InstanceRuntimePort,
    RunExecution,
    RuntimeIdentityConfigResolver,
    SessionGateway,
    SessionGatewayFactory,
    SessionLifecycleGate,
    SessionOwnershipPort,
    TakeoverRegistry,
)
from core.agent_sdk.permission_modes import SessionPermissionMode, is_available_permission_mode
from libs.datetime_utils import naive_utc_now

logger = logging.getLogger(__name__)

_SERVICEABLE_STATUSES = frozenset({"ready", "running", "stopped"})


def _is_activity_event(item: RuntimeStreamItem) -> bool:
    """Whether a stream item marks durable session activity (not a transient frame)."""
    event = item.event if item.kind == "event" else None
    if event is None:
        return False
    if event.type == "committed":
        return True
    return event.type == "terminal" and event.payload.get("code") == "completed"


class RuntimeSubscription:
    """A pre-opened runtime event stream with container-gone self-heal on read.

    ``subscribe_events`` opens the upstream connection eagerly, so an open-time
    fault is mapped to an HTTP status before a streaming response is built. This
    wraps the already-open stream: it forwards neutral stream items, and if the
    container is observed gone mid-body it triggers the generation-fenced heal +
    rebuild (the same as the open path) before ending. ``close`` propagates to the
    upstream so a client disconnect or ``generator.close()`` releases the
    connection; it is safe to call more than once.
    """

    def __init__(
        self, source: Any, *, on_container_gone: Callable[[], None], on_terminal: Callable[[], None] | None = None
    ) -> None:
        self._source = source
        self._on_container_gone = on_container_gone
        self._on_terminal = on_terminal
        self._terminal_fired = False

    def __iter__(self) -> Iterator[RuntimeStreamItem]:
        try:
            for item in self._source:
                self._maybe_fire_terminal(item)
                yield item
        except RuntimeContainerGone:
            self._on_container_gone()
            return
        finally:
            self.close()

    def _maybe_fire_terminal(self, item: RuntimeStreamItem) -> None:
        """Fire the activity callback once, on the first durable activity event."""
        if self._on_terminal is None or self._terminal_fired:
            return
        if _is_activity_event(item):
            self._terminal_fired = True
            self._on_terminal()

    def close(self) -> None:
        closer = getattr(self._source, "close", None)
        if closer is not None:
            closer()


class RuntimeRunExecution:
    """Finite Run stream with container-gone self-heal and idempotent cleanup."""

    def __init__(
        self,
        source: RunExecution,
        *,
        on_container_gone: Callable[[], None],
        on_terminal: Callable[[], None] | None = None,
    ) -> None:
        self._source = source
        self._on_container_gone = on_container_gone
        self._on_terminal = on_terminal
        self._terminal_fired = False
        self._closed = False

    @property
    def run_id(self) -> str:
        return self._source.run_id

    def __iter__(self) -> Iterator[RuntimeStreamItem]:
        try:
            for item in self._source:
                self._maybe_fire_terminal(item)
                yield item
        except RuntimeContainerGone:
            self._on_container_gone()
            return
        finally:
            self.close()

    def _maybe_fire_terminal(self, item: RuntimeStreamItem) -> None:
        """Fire the activity callback once, on the first durable activity event."""
        if self._on_terminal is None or self._terminal_fired:
            return
        if _is_activity_event(item):
            self._terminal_fired = True
            self._on_terminal()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._source.close()


class AgentSessionRuntimeFacade:
    def __init__(
        self,
        *,
        resolver: RuntimeIdentityConfigResolver,
        ownership: SessionOwnershipPort,
        instances: InstanceRuntimePort,
        gateways: SessionGatewayFactory,
        takeover: TakeoverRegistry | None = None,
        session_gate: SessionLifecycleGate | None = None,
    ) -> None:
        self._resolver = resolver
        self._ownership = ownership
        self._instances = instances
        self._gateways = gateways
        # Tracks the current takeover holder per session (决策 4: 审批权 = 最近发
        # 消息的人). None keeps the legacy behavior (no takeover gate) so existing
        # wiring / tests that do not supply one are unaffected.
        self._takeover = takeover
        # Optional management-plane lifecycle gate (Catalog row insert on first
        # send, activity projection). None keeps the legacy behavior byte-for-byte.
        self._session_gate = session_gate

    def resolve_identity(self, request: RuntimeRequest) -> ResolvedRuntimeIdentity:
        """Resolve a request to its trusted runtime identity (for scope derivation)."""
        return self._resolver.resolve(request)

    def create_session(self, request: RuntimeRequest) -> SessionSummary:
        identity = self._resolver.resolve(request)
        owned = self._ownership.create(identity, request.principal)
        return SessionSummary(session_id=owned.session_id, config_identity=identity.config_identity)

    def list_sessions(self, request: RuntimeRequest) -> list[SessionSummary | dict[str, Any]]:
        identity = self._resolver.resolve(request)
        instance = self._instances.resolve(identity)
        if instance is None or instance.status not in _SERVICEABLE_STATUSES:
            return []
        self._maybe_refresh_on_drift(identity, instance)
        try:
            return self._gateway(instance).list_sessions(instance.key)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            return []

    def get_session(self, request: RuntimeRequest, session_id: str) -> SessionDetail:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        instance = self._instances.resolve(identity)
        if instance is None:
            self._instances.request_provision(identity)
            return self._empty_detail(identity, session_id, "initializing")
        if instance.status == "maintenance":
            return self._empty_detail(identity, session_id, instance.status)
        if instance.status not in _SERVICEABLE_STATUSES:
            if instance.status == "unavailable":
                if instance.fault_code:
                    # Terminal fault: the detail probe must show unavailable, NOT
                    # trigger a rebuild — a rebuild would clear the fault and re-land
                    # it, resuming the 2s probe loop.
                    return self._empty_detail(identity, session_id, "unavailable")
                self._instances.request_rebuild(identity)
            return self._empty_detail(identity, session_id, "initializing")
        self._maybe_refresh_on_drift(identity, instance)
        try:
            messages = self._gateway(instance).history(instance.key, session_id)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            return self._empty_detail(identity, session_id, "initializing")
        except InstanceInitializing:
            return self._empty_detail(identity, session_id, "initializing")
        return SessionDetail(
            session_id=session_id,
            instance_status=instance.status,
            messages=messages,
            config_identity=identity.config_identity,
        )

    def get_attachment_content(
        self,
        request: RuntimeRequest,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        download: bool = False,
    ) -> AttachmentContent:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            return self._gateway(instance).attachment_content(
                instance.key,
                session_id,
                message_uuid,
                block_index,
                instance_id=instance.instance_id,
                generation=instance.generation,
                download=download,
            )
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None

    def send(
        self,
        request: RuntimeRequest,
        session_id: str,
        runtime_input: RuntimeInput,
        *,
        group_id: str | None = None,
        agent_id: str | None = None,
    ) -> CommandAck:
        if runtime_input.attachments:
            raise UnsupportedAttachment("legacy message attachments are not supported")
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        self._maybe_gate_send(
            identity,
            request.principal,
            session_id,
            group_id=group_id,
            agent_id=agent_id,
            first_message_text=runtime_input.text,
        )
        instance = self._require_instance(identity)
        runtime_input = self._input_with_actor(runtime_input, request.principal)
        try:
            result = self._gateway(instance).send(
                instance.key,
                session_id,
                runtime_input,
                instance_id=instance.instance_id,
                generation=instance.generation,
                tenant_id=identity.tenant_id,
            )
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        # A successful send makes this principal the current takeover holder: the
        # authority to answer this session's interactions / issue runtime control
        # follows whoever is actively driving the conversation (决策 4).
        if self._takeover is not None:
            self._takeover.record(identity, request.principal, session_id)
        if isinstance(result, CommandAck):
            return result
        return CommandAck(
            accepted=bool(result.get("accepted")),
            session_id=session_id,
            client_message_id=runtime_input.client_message_id,
            run_id=result.get("run_id"),
        )

    def execute_run(
        self,
        request: RuntimeRequest,
        session_id: str,
        runtime_input: RuntimeInput,
        *,
        group_id: str | None = None,
        agent_id: str | None = None,
    ) -> RuntimeRunExecution:
        """Atomically start a finite Run after resolving the trusted runtime boundary."""
        if runtime_input.attachments:
            raise UnsupportedAttachment("legacy message attachments are not supported")
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        self._maybe_gate_send(
            identity,
            request.principal,
            session_id,
            group_id=group_id,
            agent_id=agent_id,
            first_message_text=runtime_input.text,
        )
        instance = self._require_instance(identity)
        runtime_input = self._input_with_actor(runtime_input, request.principal)
        try:
            source = self._gateway(instance).execute_run(instance.key, session_id, runtime_input)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        if self._takeover is not None:
            self._takeover.record(identity, request.principal, session_id)
        return RuntimeRunExecution(
            source,
            on_container_gone=lambda: self._heal_container(identity, instance),
            on_terminal=self._activity_callback(identity, session_id),
        )

    def subscribe_events(self, request: RuntimeRequest, session_id: str) -> RuntimeSubscription:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            source = self._gateway(instance).subscribe(
                instance.key,
                session_id,
                actor_type=request.principal.actor_type,
                actor_id=request.principal.actor_id,
            )
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        return RuntimeSubscription(
            source,
            on_container_gone=lambda: self._heal_container(identity, instance),
            on_terminal=self._activity_callback(identity, session_id),
        )

    def subscribe_app_events(self, request: RuntimeRequest) -> RuntimeSubscription:
        """App-scoped invalidation stream (T1 downlink), independent of any session.

        The stream lives at the app level so it survives session switches — the
        precise projection bug this channel fixes. Access is gated by the identity
        resolver (the app must be visible to the principal); no per-session
        ownership check applies. Raw SSE frames are relayed unparsed.
        """
        identity = self._resolver.resolve(request)
        instance = self._require_instance(identity)
        try:
            source = self._gateway(instance).subscribe_app_events(instance.key)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        return RuntimeSubscription(
            source,
            on_container_gone=lambda: self._heal_container(identity, instance),
        )

    def stop(self, request: RuntimeRequest, target: StopTarget, *, client_message_id: str) -> CommandAck:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, target.session_id)
        instance = self._require_instance(identity)
        try:
            result = self._gateway(instance).stop(instance.key, target, client_message_id=client_message_id)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        if isinstance(result, CommandAck):
            return result
        return CommandAck(
            accepted=bool(result.get("accepted")),
            session_id=target.session_id,
            client_message_id=client_message_id,
            run_id=result.get("run_id") or target.run_id,
        )

    def resolve_interaction(
        self,
        request: RuntimeRequest,
        session_id: str,
        request_id: str,
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        """Answer a pending HITL interaction (决策 3/4).

        Gated by the takeover check: only the principal currently driving the
        session may answer its interactions. The decision is forwarded to the
        Runner's broker, which resolves the pending ``can_use_tool`` future.
        """
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        self._require_takeover(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            return self._gateway(instance).resolve_interaction(instance.key, session_id, request_id, decision)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None

    def set_permission_mode(
        self,
        request: RuntimeRequest,
        session_id: str,
        mode: SessionPermissionMode | str,
        *,
        client_request_id: str,
    ) -> dict[str, Any]:
        """Switch the session's permission mode (决策 5/6), takeover-gated."""
        if not is_available_permission_mode(mode):
            raise RuntimeControlRejected(f"unsupported permission mode: {mode}")
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        self._require_takeover(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            return self._gateway(instance).set_permission_mode(
                instance.key, session_id, mode, client_request_id=client_request_id
            )
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None

    def set_model(
        self,
        request: RuntimeRequest,
        session_id: str,
        model: str | None,
        *,
        client_request_id: str,
    ) -> dict[str, Any]:
        """Switch the session's model, takeover-gated."""
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        self._require_takeover(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            return self._gateway(instance).set_model(
                instance.key, session_id, model, client_request_id=client_request_id
            )
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None

    def _require_takeover(
        self, identity: ResolvedRuntimeIdentity, principal: RuntimePrincipal, session_id: str
    ) -> None:
        """Enforce that ``principal`` is the current takeover holder (决策 4).

        No registry configured keeps the legacy ungated behavior. When present,
        a non-holder (or an as-yet-unestablished holder) is refused so a peer
        cannot answer another driver's interaction / hijack runtime control.
        """
        if self._takeover is None:
            return
        if not self._takeover.is_holder(identity, principal, session_id):
            raise ApprovalAuthorityTransferred("approval authority is held by another session participant")

    def _require_instance(self, identity: ResolvedRuntimeIdentity) -> InstanceBinding:
        instance = self._instances.resolve(identity)
        if instance is None:
            self._instances.request_provision(identity)
            raise InstanceInitializing("runtime instance is being provisioned")
        if instance.status == "maintenance":
            raise InstanceMaintenance("runtime instance is in maintenance mode")
        if instance.status == "unavailable":
            if instance.fault_code:
                raise InstanceConfigFault(
                    f"runtime instance has a terminal fault: {instance.fault_code}"
                )
            self._instances.request_rebuild(identity)
            raise InstanceInitializing("runtime instance is being rebuilt")
        if instance.status not in _SERVICEABLE_STATUSES:
            raise InstanceInitializing("runtime instance is still initializing")
        self._maybe_refresh_on_drift(identity, instance)
        return instance

    def _maybe_refresh_on_drift(self, identity: ResolvedRuntimeIdentity, instance: InstanceBinding) -> None:
        """Trigger a background rebuild when a serviceable instance's applied config
        no longer matches the desired one, without disturbing the current request.

        A draft save or publish moves that role's desired fingerprint ahead of
        the fingerprint the running container was built with. This asks
        the lifecycle owner to rebuild (which claims a new generation and moves the
        instance to INITIALIZING), while the caller keeps serving this turn from the
        current container — transparent and non-blocking, never a 409.

        Only called on a serviceable instance, so an in-flight rebuild
        (INITIALIZING) is never re-probed: that is the idempotency guard against a
        rebuild storm while ``applied`` is still stale and ``desired`` is new. A
        missing ``applied`` fingerprint (pre-C6 row / bare ensure) is "unknown", not
        "different", so it never triggers a rebuild.
        """
        applied = instance.applied_config_fingerprint
        if applied is not None and applied != identity.config_identity.fingerprint:
            self._instances.request_rebuild(identity)

    def _heal_container(self, identity: ResolvedRuntimeIdentity, instance: InstanceBinding) -> None:
        """Queue one rebuild when the container this request observed is really gone.

        Recreate claims the next generation before an in-flight request observes
        the 409. Re-read the row first. A moved generation or an initializing
        rebuild means this 409 is that rebuild's own wake; marking the row
        unavailable would make the next task replace the container again.
        """
        current = self._instances.resolve(identity)
        if current is None:
            self._instances.request_rebuild(identity)
            return
        if current.generation != instance.generation or current.status in {"initializing", "maintenance"}:
            return
        if self._instances.mark_unavailable(current):
            self._instances.request_rebuild(identity)

    def _gateway(self, instance: InstanceBinding) -> SessionGateway:
        if not instance.node_id:
            raise InstanceUnavailable("runtime node is unavailable")
        return self._gateways.for_node(instance.node_id)

    def _maybe_gate_send(
        self,
        identity: ResolvedRuntimeIdentity,
        principal: RuntimePrincipal,
        session_id: str,
        *,
        group_id: str | None,
        agent_id: str | None,
        first_message_text: str | None = None,
    ) -> None:
        """Lifecycle-gate a run entry point when a management gate is wired.

        The gate inserts the Catalog row on the first message and refuses a
        ``deleting`` session. ``first_message_text`` seeds the auto-title on that
        insert. A missing gate (legacy wiring) is a no-op so the runtime plane
        never depends on the Catalog existing.
        """
        if self._session_gate is None:
            return
        self._session_gate.ensure_send(
            identity,
            principal,
            session_id,
            group_id=group_id,
            agent_id=agent_id,
            first_message_text=first_message_text,
        )

    def _activity_callback(self, identity: ResolvedRuntimeIdentity, session_id: str) -> Callable[[], None] | None:
        """One-shot callback projecting durable activity to the Catalog (if gated).

        Returns ``None`` when no gate is wired, so subscription/run iteration keeps
        its legacy byte-for-byte behavior.
        """
        if self._session_gate is None:
            return None
        return lambda: self._sync_activity(identity, session_id)

    def _sync_activity(self, identity: ResolvedRuntimeIdentity, session_id: str) -> None:
        """Best-effort project a finished run back to the Catalog.

        Fires once per stream on the first durable event (committed, or a
        completed terminal): advances ``last_activity_at`` + transcript state.
        Failures are logged, never raised — a Catalog fault must not break a
        live message stream.

        Unread marking is NOT done here: the AppEventBus T2 uplink
        (Runner → Node → Console ``agent-nodes/event-report`` →
        ``mark_unread_after_run``) is the single authoritative source, so every
        run end marks unread exactly once regardless of who consumed the stream.
        """
        gate = self._session_gate
        if gate is None:
            return
        try:
            gate.sync_activity(
                identity, session_id, event_time=naive_utc_now(), transcript_status="available"
            )
        except Exception:
            logger.exception("session activity sync failed session_id=%s", session_id)

    @staticmethod
    def _input_with_actor(runtime_input: RuntimeInput, principal: RuntimePrincipal) -> RuntimeInput:
        """Stamp the requesting principal's actor onto an immutable RuntimeInput.

        The actor (``actor_type`` + ``actor_id``) travels with the message to the
        Node, which re-derives the real requesting identity for knowledge retrieval
        (audit log + model scoping) the same way dify-main does, rather than
        inventing an app-owner or fixed account. ``None`` identity only when the
        input already carries its own (already-stamped) actor, so a re-stamp never
        overwrites it.
        """
        if runtime_input.actor_id:
            return runtime_input
        return runtime_input.model_copy(update={"actor_type": principal.actor_type, "actor_id": principal.actor_id})

    @staticmethod
    def _empty_detail(identity: ResolvedRuntimeIdentity, session_id: str, status: str) -> SessionDetail:
        return SessionDetail(
            session_id=session_id,
            instance_status=status,
            messages=[],
            config_identity=identity.config_identity,
        )

"""Shared use cases for Preview and Published Agent sessions."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    InstanceBinding,
    ResolvedRuntimeIdentity,
    RuntimeInput,
    RuntimeRequest,
    RuntimeStreamItem,
    SessionDetail,
    SessionSummary,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeContainerGone,
    UnsupportedAttachment,
)
from core.agent_sdk.application.session_runtime.ports import (
    InstanceRuntimePort,
    RuntimeIdentityConfigResolver,
    SessionGateway,
    SessionGatewayFactory,
    SessionOwnershipPort,
)

_SERVICEABLE_STATUSES = frozenset({"ready", "running", "stopped"})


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

    def __init__(self, source: Any, *, on_container_gone: Callable[[], None]) -> None:
        self._source = source
        self._on_container_gone = on_container_gone

    def __iter__(self) -> Iterator[RuntimeStreamItem]:
        try:
            yield from self._source
        except RuntimeContainerGone:
            self._on_container_gone()
            return
        finally:
            self.close()

    def close(self) -> None:
        closer = getattr(self._source, "close", None)
        if closer is not None:
            closer()


class AgentSessionRuntimeFacade:
    def __init__(
        self,
        *,
        resolver: RuntimeIdentityConfigResolver,
        ownership: SessionOwnershipPort,
        instances: InstanceRuntimePort,
        gateways: SessionGatewayFactory,
    ) -> None:
        self._resolver = resolver
        self._ownership = ownership
        self._instances = instances
        self._gateways = gateways

    def create_session(self, request: RuntimeRequest) -> SessionSummary:
        identity = self._resolver.resolve(request)
        owned = self._ownership.create(identity, request.principal)
        return SessionSummary(session_id=owned.session_id, config_identity=identity.config_identity)

    def list_sessions(self, request: RuntimeRequest) -> list[SessionSummary | dict[str, Any]]:
        identity = self._resolver.resolve(request)
        instance = self._instances.resolve(identity)
        if instance is None or instance.status not in _SERVICEABLE_STATUSES:
            return []
        try:
            return self._gateway(instance).list_sessions(identity.app_id)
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
                self._instances.request_rebuild(identity)
            return self._empty_detail(identity, session_id, "initializing")
        try:
            messages = self._gateway(instance).history(identity.app_id, session_id)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            return self._empty_detail(identity, session_id, "initializing")
        return SessionDetail(
            session_id=session_id,
            instance_status=instance.status,
            messages=messages,
            config_identity=identity.config_identity,
        )

    def send(self, request: RuntimeRequest, session_id: str, runtime_input: RuntimeInput) -> CommandAck:
        if runtime_input.attachments:
            raise UnsupportedAttachment("message attachments are not supported yet")
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            result = self._gateway(instance).send(identity.app_id, session_id, runtime_input)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        if isinstance(result, CommandAck):
            return result
        return CommandAck(
            accepted=bool(result.get("accepted")),
            session_id=session_id,
            client_message_id=runtime_input.client_message_id,
            run_id=result.get("run_id"),
        )

    def subscribe_events(self, request: RuntimeRequest, session_id: str) -> RuntimeSubscription:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, session_id)
        instance = self._require_instance(identity)
        try:
            source = self._gateway(instance).subscribe(identity.app_id, session_id)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        return RuntimeSubscription(source, on_container_gone=lambda: self._heal_container(identity, instance))

    def stop(self, request: RuntimeRequest, target: StopTarget, *, client_message_id: str) -> CommandAck:
        identity = self._resolver.resolve(request)
        self._ownership.require(identity, request.principal, target.session_id)
        instance = self._require_instance(identity)
        try:
            result = self._gateway(instance).stop(identity.app_id, target)
        except RuntimeContainerGone:
            self._heal_container(identity, instance)
            raise InstanceInitializing("runtime container is being rebuilt") from None
        if isinstance(result, CommandAck):
            return result
        return CommandAck(
            accepted=bool(result.get("accepted")),
            session_id=target.session_id,
            client_message_id=client_message_id,
            run_id=result.get("run_id"),
        )

    def _require_instance(self, identity: ResolvedRuntimeIdentity) -> InstanceBinding:
        instance = self._instances.resolve(identity)
        if instance is None:
            self._instances.request_provision(identity)
            raise InstanceInitializing("runtime instance is being provisioned")
        if instance.status == "maintenance":
            raise InstanceMaintenance("runtime instance is in maintenance mode")
        if instance.status == "unavailable":
            self._instances.request_rebuild(identity)
            raise InstanceInitializing("runtime instance is being rebuilt")
        if instance.status not in _SERVICEABLE_STATUSES:
            raise InstanceInitializing("runtime instance is still initializing")
        return instance

    def _heal_container(self, identity: ResolvedRuntimeIdentity, instance: InstanceBinding) -> None:
        if self._instances.mark_unavailable(instance):
            self._instances.request_rebuild(identity)

    def _gateway(self, instance: InstanceBinding) -> SessionGateway:
        if not instance.node_id:
            raise InstanceUnavailable("runtime node is unavailable")
        return self._gateways.for_node(instance.node_id)

    @staticmethod
    def _empty_detail(identity: ResolvedRuntimeIdentity, session_id: str, status: str) -> SessionDetail:
        return SessionDetail(
            session_id=session_id,
            instance_status=status,
            messages=[],
            config_identity=identity.config_identity,
        )

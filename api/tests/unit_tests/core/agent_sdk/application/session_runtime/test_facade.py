from __future__ import annotations

from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    ConfigIdentity,
    InstanceBinding,
    OwnedSession,
    ResolvedRuntimeIdentity,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    PublishedRuntimeUnsupported,
    RuntimeContainerGone,
    RuntimeControlRejected,
    RuntimeTargetNotFound,
    UnsupportedAttachment,
)
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade


class _FakeSubscription:
    def __init__(self, items: list, *, iter_error: Exception | None = None, run_id: str = "run-a") -> None:
        self._items = items
        self._iter_error = iter_error
        self.run_id = run_id
        self.closed = False

    def __iter__(self):
        yield from self._items
        if self._iter_error is not None:
            raise self._iter_error

    def close(self) -> None:
        self.closed = True


def _request(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(tenant_id="tenant-a", actor_type="account", actor_id="account-a"),
        role=role,
        requested_agent_id="agent-a" if role is RuntimeRole.PREVIEW else None,
    )


def _identity(role: RuntimeRole = RuntimeRole.PREVIEW) -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="tenant-a",
        app_id="app-a",
        agent_id="agent-a",
        config_identity=ConfigIdentity(
            role=role,
            source_kind="active_snapshot" if role is RuntimeRole.PREVIEW else "frozen_snapshot",
            source_id="snapshot-a",
            version="7",
            fingerprint="fingerprint-a",
            transitional=role is RuntimeRole.PREVIEW,
        ),
    )


def _instance(
    status: str = "ready",
    generation: int = 3,
    *,
    applied_config_fingerprint: str | None = "fingerprint-a",
    fault_code: str | None = None,
) -> InstanceBinding:
    return InstanceBinding(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status=status,
        generation=generation,
        applied_config_fingerprint=applied_config_fingerprint,
        fault_code=fault_code,
    )


def _facade(*, identity: ResolvedRuntimeIdentity | None = None, instance: InstanceBinding | None = None):
    resolver = Mock()
    resolver.resolve.return_value = identity or _identity()
    ownership = Mock()
    ownership.create.return_value = OwnedSession(session_id="session-a")
    ownership.require.side_effect = lambda resolved, principal, session_id: OwnedSession(session_id=session_id)
    instances = Mock()
    instances.resolve.return_value = instance
    gateway = Mock()
    gateways = Mock()
    gateways.for_node.return_value = gateway
    facade = AgentSessionRuntimeFacade(
        resolver=resolver,
        ownership=ownership,
        instances=instances,
        gateways=gateways,
    )
    return facade, resolver, ownership, instances, gateways, gateway


def test_create_resolves_canonical_identity_before_allocating_session() -> None:
    facade, resolver, ownership, _, gateways, _ = _facade()

    result = facade.create_session(_request())

    assert result.session_id == "session-a"
    assert result.config_identity.transitional is True
    resolver.resolve.assert_called_once_with(_request())
    ownership.create.assert_called_once_with(_identity(), _request().principal)
    gateways.for_node.assert_not_called()


def test_owner_chain_miss_never_reaches_instance_or_gateway() -> None:
    facade, resolver, ownership, instances, gateways, _ = _facade()
    resolver.resolve.side_effect = RuntimeTargetNotFound("agent not found")

    with pytest.raises(RuntimeTargetNotFound):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    ownership.require.assert_not_called()
    instances.resolve.assert_not_called()
    gateways.for_node.assert_not_called()


def test_list_non_serviceable_returns_empty_without_node_call() -> None:
    facade, _, _, _, gateways, _ = _facade(instance=_instance("initializing"))

    assert facade.list_sessions(_request()) == []
    gateways.for_node.assert_not_called()


def test_list_container_gone_heals_and_returns_empty() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.list_sessions.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = True

    assert facade.list_sessions(_request()) == []

    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_send_rejects_attachments_before_runtime_access() -> None:
    facade, _, ownership, instances, gateways, _ = _facade(instance=_instance())

    with pytest.raises(UnsupportedAttachment):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(
                client_message_id="message-a",
                attachments=[AttachmentRef(kind="workspace_file", reference="uploads/a.txt")],
            ),
        )

    ownership.require.assert_not_called()
    instances.resolve.assert_not_called()
    gateways.for_node.assert_not_called()


def test_send_missing_instance_requests_provision_and_reports_initializing() -> None:
    facade, _, ownership, instances, gateways, _ = _facade(instance=None)

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    ownership.require.assert_called_once()
    instances.request_provision.assert_called_once_with(_identity())
    gateways.for_node.assert_not_called()


def test_send_unavailable_requests_rebuild_and_reports_initializing() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=_instance("unavailable"))

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.request_rebuild.assert_called_once_with(_identity())
    gateways.for_node.assert_not_called()


def test_send_unavailable_with_terminal_fault_short_circuits_rebuild() -> None:
    # A terminal fault must NOT re-enqueue a rebuild (which would clear the fault,
    # re-land it, and resume the request→ensure→re-fault loop). It surfaces a
    # distinct config fault instead.
    facade, _, _, instances, gateways, _ = _facade(
        instance=_instance("unavailable", fault_code="invalid_lifecycle_body")
    )

    with pytest.raises(InstanceConfigFault):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_send_initializing_does_not_enqueue_duplicate_lifecycle_task() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=_instance("initializing"))

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.request_provision.assert_not_called()
    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_send_maintenance_does_not_rebuild() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=_instance("maintenance"))

    with pytest.raises(InstanceMaintenance):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.mark_unavailable.assert_not_called()
    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_detail_missing_instance_provisions_and_returns_initializing_projection() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=None)

    detail = facade.get_session(_request(), "session-a")

    assert detail.instance_status == "initializing"
    assert detail.messages == []
    instances.request_provision.assert_called_once_with(_identity())
    gateways.for_node.assert_not_called()


def test_detail_maintenance_returns_maintenance_without_rebuild() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=_instance("maintenance"))

    detail = facade.get_session(_request(), "session-a")

    assert detail.instance_status == "maintenance"
    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_detail_unavailable_with_terminal_fault_does_not_rebuild() -> None:
    # The detail probe is the hot 2s loop: on a terminal fault it must show
    # "unavailable" directly instead of request_rebuild, or the probe would
    # resume the clear-fault → ensure → re-fault cycle.
    facade, _, _, instances, gateways, _ = _facade(
        instance=_instance("unavailable", fault_code="forbidden_runtime_env")
    )

    detail = facade.get_session(_request(), "session-a")

    assert detail.instance_status == "unavailable"
    assert detail.messages == []
    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_container_gone_rebuilds_only_after_generation_fenced_transition() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.send.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = True

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_container_gone_after_generation_moved_does_not_heal() -> None:
    # The 409 belongs to the generation this request read. A rebuild that already
    # claimed the next generation must not be marked unavailable or queued again.
    observed = _instance(generation=3)
    current = _instance(generation=4)
    facade, _, _, instances, _, gateway = _facade(instance=observed)
    instances.resolve.side_effect = [observed, current]
    gateway.send.side_effect = RuntimeContainerGone("app-a")

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.mark_unavailable.assert_not_called()
    instances.request_rebuild.assert_not_called()


def test_container_gone_while_rebuild_is_initializing_does_not_heal() -> None:
    observed = _instance(generation=3)
    current = _instance(status="initializing", generation=3)
    facade, _, _, instances, _, gateway = _facade(instance=observed)
    instances.resolve.side_effect = [observed, current]
    gateway.list_sessions.side_effect = RuntimeContainerGone("app-a")

    assert facade.list_sessions(_request()) == []

    instances.mark_unavailable.assert_not_called()
    instances.request_rebuild.assert_not_called()


def test_stale_container_gone_transition_does_not_enqueue_duplicate_rebuild() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.send.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = False

    with pytest.raises(InstanceInitializing):
        facade.send(
            _request(),
            "session-a",
            RuntimeInput(client_message_id="message-a", text="hello"),
        )

    instances.request_rebuild.assert_not_called()


def test_published_resolution_fails_closed_before_runtime_access() -> None:
    facade, resolver, ownership, instances, gateways, _ = _facade()
    resolver.resolve.side_effect = PublishedRuntimeUnsupported("publish data layer unavailable")

    with pytest.raises(PublishedRuntimeUnsupported):
        facade.create_session(_request(RuntimeRole.PUBLISHED))

    ownership.create.assert_not_called()
    instances.resolve.assert_not_called()
    gateways.for_node.assert_not_called()


def test_events_are_exposed_as_runtime_stream_items_not_http_sse_chunks() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent, RuntimeStreamItem

    gateway.subscribe.return_value = _FakeSubscription(
        [
            RuntimeStreamItem.runtime_event(
                RuntimeEvent(
                    type="text",
                    session_id="session-a",
                    run_id="run-a",
                    sequence=1,
                    payload={"answer": "hi"},
                )
            )
        ]
    )

    subscription = facade.subscribe_events(_request(), "session-a")
    items = list(subscription)

    assert items[0].event is not None
    assert items[0].event.type == "text"
    assert items[0].event.payload == {"answer": "hi"}


def test_events_open_container_gone_heals_before_stream_starts() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.subscribe.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = True

    with pytest.raises(InstanceInitializing):
        facade.subscribe_events(_request(), "session-a")

    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_events_mid_body_container_gone_heals_and_stops() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.subscribe.return_value = _FakeSubscription([], iter_error=RuntimeContainerGone("app-a"))
    instances.mark_unavailable.return_value = True

    items = list(facade.subscribe_events(_request(), "session-a"))

    assert items == []
    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_subscribe_events_forwards_principal_actor() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    gateway.subscribe.return_value = _FakeSubscription([])

    facade.subscribe_events(_request(), "session-a")

    gateway.subscribe.assert_called_once_with(
        _instance().key,
        "session-a",
        actor_type="account",
        actor_id="account-a",
    )


def test_events_close_propagates_to_gateway_subscription() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    source = _FakeSubscription([])
    gateway.subscribe.return_value = source

    subscription = facade.subscribe_events(_request(), "session-a")
    subscription.close()

    assert source.closed is True


def test_subscribe_app_events_relays_raw_frames_without_session_or_actor() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    gateway.subscribe_app_events.return_value = _FakeSubscription(
        ['data: {"v":1,"type":"session_run_state_changed","app_id":"app-a"}\n\n']
    )

    subscription = facade.subscribe_app_events(_request())
    frames = list(subscription)

    assert frames == ['data: {"v":1,"type":"session_run_state_changed","app_id":"app-a"}\n\n']
    # app-scoped channel: no session_id and no principal actor are forwarded — the
    # stream must survive session switches (no ownership gating per session).
    gateway.subscribe_app_events.assert_called_once_with(_instance().key)


def test_subscribe_app_events_open_container_gone_heals_and_reports_initializing() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.subscribe_app_events.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = True

    with pytest.raises(InstanceInitializing):
        facade.subscribe_app_events(_request())

    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_subscribe_app_events_mid_body_container_gone_heals_and_stops() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.subscribe_app_events.return_value = _FakeSubscription(
        ['data: {"v":1,"type":"session_run_state_changed"}\n\n'],
        iter_error=RuntimeContainerGone("app-a"),
    )
    instances.mark_unavailable.return_value = True

    frames = list(facade.subscribe_app_events(_request()))

    assert frames == ['data: {"v":1,"type":"session_run_state_changed"}\n\n']
    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_subscribe_app_events_close_propagates_to_gateway_subscription() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    source = _FakeSubscription([])
    gateway.subscribe_app_events.return_value = source

    subscription = facade.subscribe_app_events(_request())
    subscription.close()

    assert source.closed is True


def test_subscribe_app_events_missing_instance_requests_provision() -> None:
    facade, _, _, instances, gateways, _ = _facade(instance=None)

    with pytest.raises(InstanceInitializing):
        facade.subscribe_app_events(_request())

    instances.request_provision.assert_called_once_with(_identity())
    gateways.for_node.assert_not_called()


def test_execute_run_uses_published_runtime_and_records_takeover_after_start() -> None:
    facade, takeover, gateway = _facade_with_takeover()
    request = _request(RuntimeRole.PUBLISHED)
    identity = _identity(RuntimeRole.PUBLISHED)
    facade._resolver.resolve.return_value = identity
    published_instance = _instance().model_copy(update={"role": RuntimeRole.PUBLISHED})
    facade._instances.resolve.return_value = published_instance
    source = _FakeSubscription([])
    gateway.execute_run.return_value = source
    runtime_input = RuntimeInput(client_message_id="message-a", text="hello")

    execution = facade.execute_run(request, "session-a", runtime_input)

    assert execution.run_id == "run-a"
    # The facade stamps the requesting principal's actor onto the immutable input
    # so knowledge retrieval (search & eager) can be attributed to the real user.
    stamped = runtime_input.model_copy(update={"actor_type": "account", "actor_id": "account-a"})
    gateway.execute_run.assert_called_once_with(published_instance.key, "session-a", stamped)
    takeover.record.assert_called_once_with(identity, request.principal, "session-a")


def test_execute_run_container_gone_heals_before_stream_starts() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    gateway.execute_run.side_effect = RuntimeContainerGone("app-a")
    instances.mark_unavailable.return_value = True

    with pytest.raises(InstanceInitializing):
        facade.execute_run(_request(), "session-a", RuntimeInput(client_message_id="message-a", text="hello"))

    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_execute_run_mid_body_container_gone_heals_and_closes() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())
    source = _FakeSubscription([], iter_error=RuntimeContainerGone("app-a"))
    gateway.execute_run.return_value = source
    instances.mark_unavailable.return_value = True

    execution = facade.execute_run(_request(), "session-a", RuntimeInput(client_message_id="message-a", text="hello"))
    assert list(execution) == []

    assert source.closed is True
    instances.mark_unavailable.assert_called_once_with(_instance())
    instances.request_rebuild.assert_called_once_with(_identity())


def test_stop_targets_current_session_run() -> None:
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    gateway.stop.return_value = {"accepted": True}

    target = StopTarget(session_id="session-a", run_id="run-a")
    result = facade.stop(_request(), target, client_message_id="message-a")

    assert result.accepted is True
    assert result.run_id == "run-a"
    gateway.stop.assert_called_once_with(_instance().key, target, client_message_id="message-a")


# --- C6 端2: transparent config-drift refresh -------------------------------


def _drifted_instance(status: str = "ready") -> InstanceBinding:
    # applied fingerprint differs from the resolver's desired "fingerprint-a".
    return _instance(status=status, applied_config_fingerprint="stale-fingerprint")


def test_send_on_drift_requests_rebuild_but_still_serves_from_current_container() -> None:
    # A config save happened: the running container's applied fingerprint no longer
    # matches desired. The request must trigger a background rebuild AND still serve
    # this turn from the old container (transparent, non-blocking, never 409).
    facade, _, _, instances, _, gateway = _facade(instance=_drifted_instance())
    gateway.send.return_value = {"accepted": True, "run_id": "run-a"}

    result = facade.send(
        _request(),
        "session-a",
        RuntimeInput(client_message_id="message-a", text="hello"),
    )

    assert result.accepted is True  # served from the current container, not blocked
    instances.request_rebuild.assert_called_once_with(_identity())
    gateway.send.assert_called_once()  # the old container still handled this turn


def test_no_drift_when_applied_matches_desired_does_not_rebuild() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_instance())  # applied == desired
    gateway.send.return_value = {"accepted": True}

    facade.send(_request(), "session-a", RuntimeInput(client_message_id="message-a", text="hi"))

    instances.request_rebuild.assert_not_called()


def test_unknown_applied_fingerprint_is_not_treated_as_drift() -> None:
    # A pre-C6 instance / bare ensure has applied=None. That is "unknown", not
    # "different" — it must NOT trigger a rebuild loop.
    facade, _, _, instances, _, gateway = _facade(instance=_instance(applied_config_fingerprint=None))
    gateway.send.return_value = {"accepted": True}

    facade.send(_request(), "session-a", RuntimeInput(client_message_id="message-a", text="hi"))

    instances.request_rebuild.assert_not_called()


def test_initializing_instance_is_not_probed_for_drift() -> None:
    # While a rebuild is in flight the instance is INITIALIZING (non-serviceable):
    # applied is still stale and desired is new, but drift must NOT re-trigger —
    # this is the idempotency guard that prevents an infinite rebuild storm.
    facade, _, _, instances, gateways, _ = _facade(instance=_drifted_instance(status="initializing"))

    with pytest.raises(InstanceInitializing):
        facade.send(_request(), "session-a", RuntimeInput(client_message_id="message-a", text="hi"))

    instances.request_rebuild.assert_not_called()
    gateways.for_node.assert_not_called()


def test_get_session_on_drift_requests_rebuild_but_returns_current_history() -> None:
    # Viewing a session (not sending) must also trigger the transparent refresh, so
    # a user who only reads still converges — and still sees the current history.
    facade, _, _, instances, _, gateway = _facade(instance=_drifted_instance())
    gateway.history.return_value = [{"role": "user", "content": "hi"}]

    detail = facade.get_session(_request(), "session-a")

    assert detail.instance_status == "ready"
    assert detail.messages == [{"role": "user", "content": "hi"}]
    instances.request_rebuild.assert_called_once_with(_identity())


def test_list_sessions_on_drift_requests_rebuild_but_returns_current_list() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_drifted_instance())
    gateway.list_sessions.return_value = [{"session_id": "session-a"}]

    result = facade.list_sessions(_request())

    assert result == [{"session_id": "session-a"}]
    instances.request_rebuild.assert_called_once_with(_identity())


def test_subscribe_events_on_drift_requests_rebuild_but_still_opens_stream() -> None:
    facade, _, _, instances, _, gateway = _facade(instance=_drifted_instance())
    gateway.subscribe.return_value = _FakeSubscription([])

    subscription = facade.subscribe_events(_request(), "session-a")
    list(subscription)

    instances.request_rebuild.assert_called_once_with(_identity())


# --- HITL: takeover gate + resolve / control forwarding ----------------------

from core.agent_sdk.application.session_runtime.errors import ApprovalAuthorityTransferred


def _facade_with_takeover(*, is_holder: bool = True, instance: InstanceBinding | None = None):
    resolver = Mock()
    resolver.resolve.return_value = _identity()
    ownership = Mock()
    ownership.require.side_effect = lambda resolved, principal, session_id: OwnedSession(session_id=session_id)
    instances = Mock()
    instances.resolve.return_value = instance or _instance()
    gateway = Mock()
    gateways = Mock()
    gateways.for_node.return_value = gateway
    takeover = Mock()
    takeover.is_holder.return_value = is_holder
    facade = AgentSessionRuntimeFacade(
        resolver=resolver,
        ownership=ownership,
        instances=instances,
        gateways=gateways,
        takeover=takeover,
    )
    return facade, takeover, gateway


def test_send_records_takeover_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover()
    gateway.send.return_value = {"accepted": True, "run_id": "r-1"}
    facade.send(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"))
    takeover.record.assert_called_once_with(_identity(), _request().principal, "session-a")


def test_resolve_interaction_forwards_when_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover(is_holder=True)
    gateway.resolve_interaction.return_value = {"accepted": True, "request_id": "ir-1"}
    result = facade.resolve_interaction(
        _request(), "session-a", "ir-1", {"kind": "tool_permission", "behavior": "allow"}
    )
    assert result["accepted"] is True
    gateway.resolve_interaction.assert_called_once()


def test_resolve_interaction_refused_when_not_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover(is_holder=False)
    with pytest.raises(ApprovalAuthorityTransferred):
        facade.resolve_interaction(_request(), "session-a", "ir-1", {"kind": "tool_permission", "behavior": "allow"})
    gateway.resolve_interaction.assert_not_called()


def test_set_permission_mode_forwards_when_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover(is_holder=True)
    gateway.set_permission_mode.return_value = {"accepted": True}
    facade.set_permission_mode(_request(), "session-a", "acceptEdits", client_request_id="c-1")
    gateway.set_permission_mode.assert_called_once()


def test_set_permission_mode_rejects_unavailable_modes_before_gateway() -> None:
    for mode in ("dontAsk", "unknown"):
        facade, _, gateway = _facade_with_takeover(is_holder=True)
        with pytest.raises(RuntimeControlRejected):
            facade.set_permission_mode(_request(), "session-a", mode, client_request_id="c-1")
        gateway.set_permission_mode.assert_not_called()


def test_set_permission_mode_refused_when_not_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover(is_holder=False)
    with pytest.raises(ApprovalAuthorityTransferred):
        facade.set_permission_mode(_request(), "session-a", "bypassPermissions", client_request_id="c-1")
    gateway.set_permission_mode.assert_not_called()


def test_set_model_refused_when_not_holder() -> None:
    facade, takeover, gateway = _facade_with_takeover(is_holder=False)
    with pytest.raises(ApprovalAuthorityTransferred):
        facade.set_model(_request(), "session-a", "claude-opus-5", client_request_id="c-1")
    gateway.set_model.assert_not_called()


def test_no_takeover_registry_keeps_legacy_ungated_behavior() -> None:
    # Without a takeover registry (existing wiring / tests), resolve is not gated.
    facade, _, _, _, _, gateway = _facade(instance=_instance())
    gateway.resolve_interaction.return_value = {"accepted": True}
    result = facade.resolve_interaction(
        _request(), "session-a", "ir-1", {"kind": "tool_permission", "behavior": "deny"}
    )
    assert result["accepted"] is True

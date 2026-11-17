"""Runtime-facade lifecycle-gate integration (send gate + activity projection)."""

from __future__ import annotations

from unittest.mock import Mock

from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    InstanceBinding,
    OwnedSession,
    ResolvedRuntimeIdentity,
    RuntimeEvent,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    RuntimeStreamItem,
)
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade


class _FakeSubscription:
    def __init__(self, items: list, *, run_id: str = "run-a") -> None:
        self._items = items
        self.run_id = run_id
        self.closed = False

    def __iter__(self):
        yield from self._items

    def close(self) -> None:
        self.closed = True


def _request() -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(tenant_id="tenant-a", actor_type="account", actor_id="account-a"),
        role=RuntimeRole.PREVIEW,
        requested_agent_id="agent-a",
    )


def _identity() -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="tenant-a",
        app_id="app-a",
        agent_id="agent-a",
        config_identity=ConfigIdentity(
            role=RuntimeRole.PREVIEW,
            source_kind="active_snapshot",
            source_id="snapshot-a",
            version="7",
            fingerprint="fingerprint-a",
            transitional=True,
        ),
    )


def _instance() -> InstanceBinding:
    return InstanceBinding(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status="ready",
        generation=3,
        applied_config_fingerprint="fingerprint-a",
    )


def _facade(*, session_gate=None):
    resolver = Mock()
    resolver.resolve.return_value = _identity()
    ownership = Mock()
    ownership.require.side_effect = lambda *args, **kwargs: OwnedSession(session_id="session-a")
    instances = Mock()
    instances.resolve.return_value = _instance()
    gateway = Mock()
    gateways = Mock()
    gateways.for_node.return_value = gateway
    facade = AgentSessionRuntimeFacade(
        resolver=resolver,
        ownership=ownership,
        instances=instances,
        gateways=gateways,
        session_gate=session_gate,
    )
    return facade, gateway


def _event(kind: str, *, payload: dict | None = None, run_id: str | None = None) -> RuntimeStreamItem:
    return RuntimeStreamItem.runtime_event(
        RuntimeEvent(type=kind, session_id="session-a", run_id=run_id, payload=payload or {})
    )


def test_send_without_gate_is_unchanged() -> None:
    facade, gateway = _facade(session_gate=None)
    gateway.send.return_value = {"accepted": True, "run_id": "r-1"}

    result = facade.send(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"))

    assert result.accepted is True
    gateway.send.assert_called_once()


def test_send_with_gate_calls_ensure_send_before_gateway() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.send.return_value = {"accepted": True}
    order: list[str] = []
    gate.ensure_send.side_effect = lambda *args, **kwargs: order.append("gate")
    gateway.send.side_effect = lambda *args, **kwargs: order.append("send") or {"accepted": True}

    facade.send(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"))

    assert order == ["gate", "send"]
    gate.ensure_send.assert_called_once()


def test_send_with_gate_forwards_group_and_agent() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.send.return_value = {"accepted": True}

    facade.send(
        _request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"), group_id="g-1", agent_id="agent-a"
    )

    _, kwargs = gate.ensure_send.call_args
    assert kwargs["group_id"] == "g-1"
    assert kwargs["agent_id"] == "agent-a"


def test_send_with_gate_forwards_first_message_text() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.send.return_value = {"accepted": True}

    facade.send(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="帮我写一个 PRD"))

    _, kwargs = gate.ensure_send.call_args
    assert kwargs["first_message_text"] == "帮我写一个 PRD"


def test_committed_event_fires_sync_activity_once() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.subscribe.return_value = _FakeSubscription(
        [_event("committed"), _event("terminal", payload={"code": "completed"})]
    )

    list(facade.subscribe_events(_request(), "session-a"))

    assert gate.sync_activity.call_count == 1


def test_terminal_completed_fires_sync_activity_once() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.subscribe.return_value = _FakeSubscription(
        [_event("terminal", payload={"code": "completed"}, run_id="run-a")]
    )

    list(facade.subscribe_events(_request(), "session-a"))

    gate.sync_activity.assert_called_once()


def test_stream_consumption_never_marks_unread_via_gate() -> None:
    """Unread marking is owned by the AppEventBus T2 uplink (Runner→Node→Console
    event-report → mark_unread_after_run), not by stream-consumption callbacks —
    a stream consumer must not race T2's single authoritative mark (G-02)."""
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.subscribe.return_value = _FakeSubscription(
        [_event("committed"), _event("terminal", payload={"code": "completed"})]
    )

    list(facade.subscribe_events(_request(), "session-a"))

    assert not any(call[0] == "mark_unread" for call in gate.mock_calls)


def test_text_only_events_do_not_fire_sync_activity() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.subscribe.return_value = _FakeSubscription([_event("text", payload={"answer": "hi"})])

    list(facade.subscribe_events(_request(), "session-a"))

    gate.sync_activity.assert_not_called()


def test_execute_run_terminal_completed_fires_sync_activity_once() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.execute_run.return_value = _FakeSubscription([_event("terminal", payload={"code": "completed"}, run_id="run-a")])

    execution = facade.execute_run(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"))
    list(execution)

    assert gate.sync_activity.call_count == 1


def test_terminal_error_does_not_fire_sync_activity() -> None:
    gate = Mock()
    facade, gateway = _facade(session_gate=gate)
    gateway.execute_run.return_value = _FakeSubscription([_event("terminal", payload={"code": "error"}, run_id="run-a")])

    execution = facade.execute_run(_request(), "session-a", RuntimeInput(client_message_id="m-1", text="hi"))
    list(execution)

    gate.sync_activity.assert_not_called()


def test_sync_activity_failure_is_swallowed() -> None:
    gate = Mock()
    gate.sync_activity.side_effect = RuntimeError("catalog down")
    facade, gateway = _facade(session_gate=gate)
    gateway.subscribe.return_value = _FakeSubscription([_event("committed")])

    items = list(facade.subscribe_events(_request(), "session-a"))

    assert len(items) == 1  # a Catalog fault never breaks the live stream

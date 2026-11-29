from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent, RuntimeStreamItem
from services.agent_service_api_service import (
    AgentServiceApiService,
    AgentServiceRunError,
    AgentServiceRunTimeoutError,
    iter_until,
)


class Execution:
    def __init__(self, events):
        self.run_id = "run-1"
        self.events = iter(events)
        self.closed = False

    def __iter__(self):
        return self.events

    def close(self):
        self.closed = True
        closer = getattr(self.events, "close", None)
        if closer is not None:
            closer()


def event(kind: str, payload: dict):
    return RuntimeStreamItem.runtime_event(
        RuntimeEvent(type=kind, session_id="session-1", run_id="run-1", payload=payload)
    )


def request_data():
    return SimpleNamespace(principal=SimpleNamespace(actor_id="user-1"))


def test_blocking_aggregates_text_and_terminal_metadata():
    execution = Execution(
        [
            event("text", {"answer": "hello "}),
            event("text", {"answer": "world"}),
            event("terminal", {"code": "completed", "usage": {"total": 2}}),
        ]
    )
    facade = Mock()
    facade.execute_run.return_value = execution

    result = AgentServiceApiService(facade=facade, clock=Mock(return_value=0)).run_blocking(
        request_data(), "session-1", "hello", timeout=10
    )

    assert result == {
        "event": "message_end",
        "session_id": "session-1",
        "run_id": "run-1",
        "answer": "hello world",
        "metadata": {"usage": {"total": 2}},
    }
    assert execution.closed is True


def test_blocking_timeout_stops_only_target_run():
    execution = Execution([RuntimeStreamItem.heartbeat("keepalive")])
    facade = Mock()
    facade.execute_run.return_value = execution
    clock = Mock(side_effect=[0, 11])

    with pytest.raises(AgentServiceRunTimeoutError):
        AgentServiceApiService(facade=facade, clock=clock).run_blocking(
            request_data(), "session-1", "hello", timeout=10
        )

    target = facade.stop.call_args.args[1]
    assert (target.session_id, target.run_id) == ("session-1", "run-1")
    assert execution.closed is True


def test_blocking_timeout_preserves_timeout_when_targeted_stop_fails():
    execution = Execution([RuntimeStreamItem.heartbeat("keepalive")])
    facade = Mock()
    facade.execute_run.return_value = execution
    facade.stop.side_effect = RuntimeError("node unavailable")
    clock = Mock(side_effect=[0, 11])

    with pytest.raises(AgentServiceRunTimeoutError):
        AgentServiceApiService(facade=facade, clock=clock).run_blocking(
            request_data(), "session-1", "hello", timeout=10
        )

    assert execution.closed is True


def test_blocking_redacts_terminal_failure_message():
    secret = "provider rejected sk-secret-value"
    execution = Execution([event("terminal", {"code": "provider_error", "status": 502, "message": secret})])
    facade = Mock()
    facade.execute_run.return_value = execution

    with pytest.raises(AgentServiceRunError) as exc_info:
        AgentServiceApiService(facade=facade).run_blocking(request_data(), "session-1", "hello", timeout=10)

    assert exc_info.value.code == "provider_error"
    assert exc_info.value.status == 502
    assert str(exc_info.value) == "Agent run failed."
    assert secret not in str(exc_info.value)


def test_streaming_redacts_terminal_and_unexpected_error_messages():
    secret = "credential=secret"
    terminal_execution = Execution([event("terminal", {"code": "provider_error", "status": 502, "message": secret})])
    facade = Mock()
    facade.execute_run.return_value = terminal_execution
    service = AgentServiceApiService(facade=facade)

    terminal_payload = json.loads(
        list(service.run_streaming(request_data(), "session-1", "hello"))[0].removeprefix("data: ")
    )
    assert terminal_payload["message"] == "Agent run failed."
    assert secret not in str(terminal_payload)

    failing_execution = Execution([])

    def fail():
        raise RuntimeError(secret)
        yield

    failing_execution.events = fail()
    facade.execute_run.return_value = failing_execution
    error_payload = json.loads(
        list(service.run_streaming(request_data(), "session-1", "hello"))[0].removeprefix("data: ")
    )
    assert error_payload["code"] == "agent_run_error"
    assert error_payload["message"] == "Agent run failed."
    assert secret not in str(error_payload)


def test_streaming_closes_execution_and_releases_lease():
    execution = Execution([event("text", {"answer": "hello"}), event("terminal", {"code": "completed"})])
    facade = Mock()
    facade.execute_run.return_value = execution
    lease = Mock()
    stream = AgentServiceApiService(facade=facade).run_streaming(request_data(), "session-1", "hello", lease=lease)

    frames = list(stream)

    assert json.loads(frames[0].removeprefix("data: "))["event"] == "message"
    assert json.loads(frames[1].removeprefix("data: "))["event"] == "message_end"
    assert execution.closed is True
    lease.start_refresh.assert_called_once_with()
    lease.release.assert_called_once_with()


def test_blocking_failure_preserves_raw_payload_in_details():
    secret = "provider rejected sk-secret-value"
    execution = Execution([event("terminal", {"code": "provider_error", "status": 502, "message": secret})])
    facade = Mock()
    facade.execute_run.return_value = execution

    with pytest.raises(AgentServiceRunError) as exc_info:
        AgentServiceApiService(facade=facade).run_blocking(request_data(), "session-1", "hello", timeout=10)

    assert exc_info.value.details == {"code": "provider_error", "status": 502, "message": secret}


def test_iter_until_consumes_without_any_sse_subscriber():
    execution = Execution(
        [
            event("text", {"answer": "hello "}),
            event("terminal", {"code": "completed", "usage": {"total": 2}}),
        ]
    )

    items = list(iter_until(execution, deadline=1.0, clock=Mock(return_value=0)))

    assert [i.kind for i in items] == ["event", "event"]
    assert [i.event.type for i in items] == ["text", "terminal"]
    assert execution.closed is True


class TestExecuteMountsOfflineLoginBindings:
    """M3 (TRD service-api §7): execute() 前先 prepare_for_run(scope=service_api)。

    锁定:
    - 以 (tenant_id, scope_id=app_id, session_id) 三元组调 prepare,发生在 execute_run 之前;
    - prepare 任何异常仅记日志、不阻塞 run;
    - principal 无 authenticated_app_id(非 Service API 形态)→ 不 prepare。
    """

    def _request(self, **principal_overrides):
        principal = SimpleNamespace(
            tenant_id="tenant-1",
            actor_type="service_end_user",
            actor_id="end-user-1",
            authenticated_app_id="app-1",
            **principal_overrides,
        )
        return SimpleNamespace(principal=principal)

    def test_execute_prepares_bindings_before_run(self, monkeypatch):
        calls: list[dict] = []
        monkeypatch.setattr(
            "services.agent_service_api_service.prepare_for_run",
            lambda **kw: calls.append(kw) or SimpleNamespace(skipped=[]),
        )
        execution = Execution([event("terminal", {"code": "completed"})])
        facade = Mock()
        facade.execute_run.return_value = execution

        service = AgentServiceApiService(facade=facade)
        result = service.execute(self._request(), "session-1", "hello", response_mode="blocking")

        assert result is execution
        assert len(calls) == 1
        assert calls[0]["tenant_id"] == "tenant-1"
        assert calls[0]["scope_id"] == "app-1"
        assert calls[0]["session_id"] == "session-1"
        facade.execute_run.assert_called_once()

    def test_execute_forwards_session_key_to_runtime_input(self, monkeypatch):
        monkeypatch.setattr(
            "services.agent_service_api_service.prepare_for_run", lambda **_kw: SimpleNamespace(skipped=[])
        )
        execution = Execution([event("terminal", {"code": "completed"})])
        facade = Mock()
        facade.execute_run.return_value = execution

        service = AgentServiceApiService(facade=facade)
        service.execute(
            self._request(), "session-1", "hello", response_mode="blocking", session_key="external-conversation-a"
        )

        runtime_input = facade.execute_run.call_args.args[2]
        assert runtime_input.session_key == "external-conversation-a"

    def test_execute_prepare_failure_does_not_block_run(self, monkeypatch):
        def _boom(**_kw):
            raise RuntimeError("redis down")

        monkeypatch.setattr("services.agent_service_api_service.prepare_for_run", _boom)
        execution = Execution([event("terminal", {"code": "completed"})])
        facade = Mock()
        facade.execute_run.return_value = execution

        service = AgentServiceApiService(facade=facade)
        result = service.execute(self._request(), "session-1", "hello", response_mode="blocking")

        assert result is execution
        facade.execute_run.assert_called_once()

    def test_execute_skips_prepare_without_app_id(self, monkeypatch):
        calls: list[dict] = []
        monkeypatch.setattr(
            "services.agent_service_api_service.prepare_for_run",
            lambda **kw: calls.append(kw) or SimpleNamespace(skipped=[]),
        )
        execution = Execution([event("terminal", {"code": "completed"})])
        facade = Mock()
        facade.execute_run.return_value = execution

        request = SimpleNamespace(principal=SimpleNamespace(actor_id="user-1"))  # 无 authenticated_app_id
        service = AgentServiceApiService(facade=facade)
        service.execute(request, "session-1", "hello", response_mode="blocking")

        assert calls == []
        facade.execute_run.assert_called_once()

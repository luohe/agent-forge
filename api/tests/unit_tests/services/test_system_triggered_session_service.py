from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from models.account import AccountStatus, TenantAccountRole
from models.enums import WorkflowTriggerStatus
from services.system_triggered_session_service import (
    CeleryMeta,
    TriggerContext,
    TriggerRunResult,
    _resolve_tenant_owner,
    _system_runtime_request,
    _write_trigger_log,
)


def _account(status: AccountStatus = AccountStatus.ACTIVE):
    return SimpleNamespace(id="account-1", status=status)


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-1", tenant_id="tenant-1")


def _join(role: TenantAccountRole) -> SimpleNamespace:
    return SimpleNamespace(role=role, account_id="account-1", tenant_id="tenant-1")


class TestTriggerContext:
    def test_trigger_context_defaults_new_session(self):
        ctx = TriggerContext(trigger_type="schedule", text="", metadata={}, timeout=60.0)
        assert ctx.session_id is None

    def test_trigger_context_can_reuse_session(self):
        ctx = TriggerContext(
            trigger_type="schedule", text="hello", metadata={}, session_id="session-9", timeout=60.0
        )
        assert ctx.session_id == "session-9"
        assert ctx.text == "hello"


class TestTriggerRunResult:
    def test_run_result_required_fields(self):
        result = TriggerRunResult(
            session_id="session-1", run_id="run-1", status="succeeded", answer="ok", elapsed_time=1.5
        )
        assert result.session_id == "session-1"
        assert result.run_id == "run-1"
        assert result.error is None


class TestSystemRuntimeRequest:
    def test_constructs_account_principal_published(self):
        request = _system_runtime_request(_app(), _account())

        assert request.role == RuntimeRole.PUBLISHED
        assert request.principal.actor_type == "account"
        assert request.principal.actor_id == "account-1"
        assert request.principal.authenticated_app_id == "app-1"
        assert request.principal.tenant_id == "tenant-1"

    @pytest.mark.parametrize(
        "status",
        [AccountStatus.PENDING, AccountStatus.UNINITIALIZED, AccountStatus.BANNED, AccountStatus.CLOSED],
    )
    def test_non_active_account_raises_principal_unavailable(self, status):
        from services.agent_service_api_service import AgentServiceRunError

        with pytest.raises(AgentServiceRunError) as exc_info:
            _system_runtime_request(_app(), _account(status))
        assert exc_info.value.code == "principal_unavailable"


class TestResolveTenantOwner:
    def test_resolves_owner_from_tenant_account_join(self):
        session = Mock()
        join = _join(TenantAccountRole.OWNER)
        session.scalar.return_value = join
        account = SimpleNamespace(id="owner-1", status=AccountStatus.ACTIVE)

        session.get.return_value = account

        # _resolve_tenant_owner 返回 owner account，此处用 get 模拟二次取 account
        result = _resolve_tenant_owner(session, "tenant-1")

        assert result.id == "owner-1"

    def test_no_owner_raises_principal_unavailable(self):
        from services.agent_service_api_service import AgentServiceRunError

        session = Mock()
        session.scalar.return_value = None

        with pytest.raises(AgentServiceRunError) as exc_info:
            _resolve_tenant_owner(session, "tenant-1")
        assert exc_info.value.code == "principal_unavailable"

    def test_owner_account_missing_raises_principal_unavailable(self):
        from services.agent_service_api_service import AgentServiceRunError

        session = Mock()
        session.scalar.return_value = _join(TenantAccountRole.OWNER)
        session.get.return_value = None  # account 不存在

        with pytest.raises(AgentServiceRunError) as exc_info:
            _resolve_tenant_owner(session, "tenant-1")
        assert exc_info.value.code == "principal_unavailable"


class TestWriteTriggerLog:
    def _write(self, *, trigger_type="webhook", run_result=None, celery_meta=None) -> Mock:
        session = Mock()
        ctx = TriggerContext(trigger_type=trigger_type, text="hello", metadata={"k": "v"}, timeout=60.0)
        status = (
            WorkflowTriggerStatus(run_result.status) if run_result is not None else WorkflowTriggerStatus.SUCCEEDED
        )
        log = _write_trigger_log(
            session,
            app_model=_app(),
            account=_account(),
            trigger_context=ctx,
            status=status,
            run_result=run_result,
            celery_meta=celery_meta,
        )
        session.add.assert_called_once_with(log)
        return log

    def test_successful_webhook_log_stamps_agent_identity(self):
        result = TriggerRunResult(
            session_id="session-1", run_id="run-1", status="succeeded", answer="ok", elapsed_time=1.2
        )
        log = self._write(
            run_result=result,
            celery_meta=CeleryMeta(task_id="task-1", queue_name="celery", retry_count=0),
        )

        assert log.tenant_id == "tenant-1"
        assert log.app_id == "app-1"
        assert log.workflow_id == "app-1"  # agent 无 workflow，签名用 app_id
        assert log.workflow_run_id is None
        assert log.session_id == "session-1"
        assert log.run_id == "run-1"
        assert log.root_node_id is None
        assert log.trigger_type.value == "webhook"
        assert log.status.value == "succeeded"
        assert log.error is None
        assert log.queue_name == "celery"
        assert log.celery_task_id == "task-1"
        assert log.retry_count == 0
        assert log.created_by_role.value == "account"
        assert log.created_by == "account-1"
        assert log.elapsed_time == 1.2
        assert log.triggered_at is not None
        assert log.finished_at is not None

        assert json.loads(log.trigger_metadata) == {"k": "v"}
        assert json.loads(log.trigger_data) == {"k": "v"}
        assert json.loads(log.inputs) == {}
        assert json.loads(log.outputs) == {"answer": "ok"}

    def test_schedule_log_maps_schedule_trigger_type(self):
        log = self._write(
            trigger_type="schedule",
            celery_meta=CeleryMeta(task_id=None, queue_name="schedule", retry_count=1),
        )
        assert log.trigger_type.value == "schedule"
        assert log.queue_name == "schedule"
        assert log.celery_task_id is None
        assert log.retry_count == 1

    def test_failed_log_keeps_raw_terminal_payload(self):
        result = TriggerRunResult(
            session_id="session-1",
            run_id="run-1",
            status="failed",
            answer="",
            error='{"code": "provider_error", "status": 502}',
            elapsed_time=0.5,
        )
        log = self._write(
            run_result=result,
            celery_meta=CeleryMeta(task_id="task-2", queue_name="celery", retry_count=0),
        )

        assert log.status.value == "failed"
        assert log.error == '{"code": "provider_error", "status": 502}'

    def test_new_session_log_has_no_run_result(self):
        log = self._write(run_result=None, celery_meta=None)
        assert log.session_id is None
        assert log.run_id is None
        assert log.outputs is None
        assert log.elapsed_time is None
        assert log.finished_at is None
        assert log.queue_name == ""
        assert log.celery_task_id is None
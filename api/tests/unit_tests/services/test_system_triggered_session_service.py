from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent, RuntimeRole, RuntimeStreamItem
from models.account import AccountStatus, TenantAccountRole
from models.enums import WorkflowTriggerStatus
from services.agent_service_api_service import AgentServiceRunError, AgentServiceRunTimeoutError
from services.system_triggered_session_service import (
    CeleryMeta,
    SystemTriggeredSessionService,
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


class Execution:
    def __init__(self, events, run_id="run-1"):
        self.run_id = run_id
        self.events = iter(events)
        self.closed = False

    def __iter__(self):
        return self.events

    def close(self):
        self.closed = True


def event(kind: str, payload: dict, run_id="run-1"):
    return RuntimeStreamItem.runtime_event(
        RuntimeEvent(type=kind, session_id="session-1", run_id=run_id, payload=payload)
    )


def _facade(events=(), run_id="run-1"):
    facade = Mock()
    facade.create_session.return_value = SimpleNamespace(session_id="session-1")
    facade.execute_run.return_value = Execution(events, run_id=run_id)
    return facade


def _db_session():
    session = MagicMock()
    return session


def _session_factory(db_session=None):
    db_session = db_session or _db_session()
    factory = Mock()
    factory.create_session.return_value = MagicMock()
    factory.create_session.return_value.__enter__.return_value = db_session
    return factory, db_session


class TestTriggerContext:
    def test_trigger_context_defaults_new_session(self):
        ctx = TriggerContext(trigger_type="schedule", text="", metadata={}, timeout=60.0)
        assert ctx.session_id is None

    def test_trigger_context_can_reuse_session(self):
        ctx = TriggerContext(trigger_type="schedule", text="hello", metadata={}, session_id="session-9", timeout=60.0)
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

        session = Mock()
        session.scalar.return_value = None

        with pytest.raises(AgentServiceRunError) as exc_info:
            _resolve_tenant_owner(session, "tenant-1")
        assert exc_info.value.code == "principal_unavailable"

    def test_owner_account_missing_raises_principal_unavailable(self):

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
        status = WorkflowTriggerStatus(run_result.status) if run_result is not None else WorkflowTriggerStatus.SUCCEEDED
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


class TestSystemTriggeredSessionService:
    def _service(self, facade, factory):
        return SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

    def _ctx(self, **kwargs):
        defaults = {"trigger_type": "webhook", "text": "hello", "metadata": {"k": "v"}, "timeout": 60.0}
        defaults.update(kwargs)
        return TriggerContext(**defaults)

    def test_successful_run_aggregates_answer_and_writes_audit(self):
        facade = _facade([event("text", {"answer": "hello "}), event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        result = service.run(_app(), _account(), self._ctx())

        assert result.status == "succeeded"
        assert result.answer == "hello "
        assert result.session_id == "session-1"
        assert result.run_id == "run-1"
        assert result.error is None

        facade.create_session.assert_called_once()
        runtime_input = facade.execute_run.call_args.args[2]
        assert runtime_input.text == "hello"
        assert runtime_input.response_mode == "blocking"

        assert db_session.commit.called
        written = db_session.add.call_args.args[0]
        assert written.status.value == "succeeded"

    def test_reuses_session_when_session_id_provided(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        service.run(_app(), _account(), self._ctx(session_id="session-9"))

        facade.create_session.assert_not_called()
        assert facade.execute_run.call_args.args[1] == "session-9"

    def test_failed_terminal_returns_failed_and_keeps_details(self):
        payload = {"code": "provider_error", "status": 502, "message": "sk-secret"}
        facade = _facade([event("terminal", payload)])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        result = service.run(_app(), _account(), self._ctx())

        assert result.status == "failed"
        assert result.answer == ""
        assert "provider_error" in result.error

        written = db_session.add.call_args.args[0]
        assert written.status.value == "failed"
        assert "provider_error" in written.error

    def test_timeout_stops_target_run_and_returns_failed(self):
        class TimedOut:
            def __iter__(self):
                return self

            def __next__(self):
                raise AgentServiceRunTimeoutError()

        execution = Execution(TimedOut(), run_id="run-1")
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-1")
        facade.execute_run.return_value = execution
        factory, db_session = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

        result = service.run(_app(), _account(), self._ctx(timeout=10.0))

        assert result.status == "failed"
        assert result.error is not None

        assert facade.stop.called
        stop_target = facade.stop.call_args.args[1]
        assert (stop_target.session_id, stop_target.run_id) == ("session-1", "run-1")

        written = db_session.add.call_args.args[0]
        assert written.status.value == "failed"


class TestBridgeContinuity:
    """trigger-session-continuity P1: bridge.run() 的 resume / 降级 / 归因路径。"""

    def _service(self, facade, factory):
        return SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

    def _ctx(self, **kwargs):
        defaults = {
            "trigger_type": "schedule",
            "text": "hello",
            "metadata": {"trigger_id": "tid-1"},
            "timeout": 60.0,
        }
        defaults.update(kwargs)
        return TriggerContext(**defaults)

    def test_no_conversation_key_marks_failed_no_hint(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        result = service.run(_app(), _account(), self._ctx(conversation_key=None))

        assert result.resume_attempted is False
        assert result.resume_outcome == "failed_no_hint"
        facade.create_session.assert_called_once()
        written = db_session.add.call_args.args[0]
        assert written.resume_attempted is False
        assert written.resume_outcome == "failed_no_hint"
        assert written.conversation_key is None

    def test_conversation_key_resumes_last_session(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-prev",
        ) as find_mock:
            result = service.run(
                _app(),
                _account(),
                self._ctx(conversation_key="trigger:tid-1", continuity_window_seconds=1800),
            )

        assert result.resume_attempted is True
        assert result.resume_outcome == "success"
        facade.create_session.assert_not_called()
        assert facade.execute_run.call_args.args[1] == "sess-prev"
        assert result.session_id == "sess-prev"
        find_mock.assert_called_once()
        assert find_mock.call_args.kwargs["within_seconds"] == 1800
        written = db_session.add.call_args.args[0]
        assert written.conversation_key == "trigger:tid-1"
        assert written.resume_attempted is True
        assert written.resume_outcome == "success"

    def test_conversation_key_no_match_creates_new_with_attribution(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value=None,
        ):
            result = service.run(
                _app(),
                _account(),
                self._ctx(conversation_key="trigger:tid-1"),
            )

        assert result.resume_attempted is True
        assert result.resume_outcome == "failed_conversation_not_found"
        facade.create_session.assert_called_once()
        assert result.session_id == "session-1"
        written = db_session.add.call_args.args[0]
        assert written.resume_attempted is True
        assert written.resume_outcome == "failed_conversation_not_found"

    def test_lookup_exception_attributed_failed_runtime_error(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            side_effect=RuntimeError("pg down"),
        ):
            result = service.run(
                _app(),
                _account(),
                self._ctx(conversation_key="trigger:tid-1"),
            )

        assert result.resume_attempted is True
        assert result.resume_outcome == "failed_runtime_error"
        facade.create_session.assert_called_once()
        assert result.status == "succeeded"

    def test_resume_failure_falls_back_to_new_session(self):
        first = Execution([event("terminal", {"code": "session_not_found", "status": 404})], run_id="run-old")
        second = Execution([event("terminal", {"code": "completed"})], run_id="run-new")
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-new")
        facade.execute_run.side_effect = [first, second]
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-old",
        ):
            result = service.run(
                _app(),
                _account(),
                self._ctx(conversation_key="trigger:tid-1"),
            )

        assert result.resume_attempted is True
        assert result.resume_outcome == "failed_session_not_found"
        assert result.status == "succeeded"
        assert result.session_id == "session-new"
        facade.create_session.assert_called_once()
        assert facade.execute_run.call_count == 2
        assert facade.execute_run.call_args_list[0].args[1] == "sess-old"
        assert facade.execute_run.call_args_list[1].args[1] == "session-new"

    def test_non_resume_failure_does_not_fall_back(self):
        facade = _facade([event("terminal", {"code": "provider_error", "status": 502})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-old",
        ):
            result = service.run(
                _app(),
                _account(),
                self._ctx(conversation_key="trigger:tid-1"),
            )

        assert result.status == "failed"
        assert "provider_error" in result.error
        facade.create_session.assert_not_called()
        facade.execute_run.assert_called_once()


class TestAdvisoryLock:
    """决策 6: advisory lock 依赖 metadata["trigger_id"] sha256 派生的 PG bigint。"""

    def _service(self, facade, factory):
        return SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

    def test_advisory_lock_called_with_sha256_derived_bigint(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        ctx = TriggerContext(
            trigger_type="schedule",
            text="hello",
            metadata={"trigger_id": "tid-42"},
            timeout=60.0,
        )
        service.run(_app(), _account(), ctx)

        execute_calls = [c for c in db_session.execute.call_args_list if "pg_advisory_xact_lock" in str(c.args[0])]
        assert execute_calls, "expected pg_advisory_xact_lock call"
        # session.execute(text(...), {"lid": lock}) — params 走 positional 而非 kwargs
        params = execute_calls[0].args[1]
        lid = params["lid"]
        assert isinstance(lid, int)
        assert -(2**63) <= lid < 2**63

    def test_no_trigger_id_skips_lock(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        ctx = TriggerContext(
            trigger_type="schedule",
            text="hello",
            metadata={},
            timeout=60.0,
        )
        service.run(_app(), _account(), ctx)

        execute_calls = [c for c in db_session.execute.call_args_list if "pg_advisory_xact_lock" in str(c.args[0])]
        assert not execute_calls


class TestBridgeLoginBinding:
    """bridge 内调 login_binding prepare/cleanup 的决策路径(决策:bridge 内调 prepare)。

    patch 点: services.system_triggered_session_service.{prepare_for_run, cleanup_run_scoped_keys}
    (bridge 在模块 import 后引用,直接 patch 模块属性即可)。
    """

    def _service(self, facade, factory):
        return SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

    def _ctx(self, trigger_id="tid-1", **kwargs):
        return TriggerContext(
            trigger_type="schedule",
            text="hello",
            metadata={"trigger_id": trigger_id},
            timeout=60.0,
            **kwargs,
        )

    def test_happy_path_prepare_called_and_metadata_injected(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        prep = Mock(skipped=[], ok=True, active_count=2)
        ctx = self._ctx()
        with (
            patch("services.system_triggered_session_service.prepare_for_run", return_value=prep) as prepare,
            patch("services.system_triggered_session_service.cleanup_run_scoped_keys") as cleanup,
        ):
            service.run(_app(), _account(), ctx)

        # prepare 拿到的 session_id 一定是最终生效的 session_id (没有 resume 时即 facade 返回)
        prepare.assert_called_once_with(tenant_id="tenant-1", trigger_id="tid-1", session_id="session-1")
        # metadata.login_binding_inject 注入了 active_count
        assert ctx.metadata["login_binding_inject"]["active_count"] == 2
        assert ctx.metadata["login_binding_inject"]["skipped"] == []
        # finally 块 cleanup
        cleanup.assert_called_once_with(tenant_id="tenant-1", trigger_id="tid-1", session_id="session-1")

    def test_prepare_raises_is_swallowed_and_run_proceeds(self):
        """_prepare_login_binding 吞掉所有 prepare 异常,业务保底 (契约:登录绑定失败不阻塞 trigger)。"""
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        ctx = self._ctx()
        with (
            patch(
                "services.system_triggered_session_service.prepare_for_run",
                side_effect=RuntimeError("redis down"),
            ),
            patch("services.system_triggered_session_service.cleanup_run_scoped_keys") as cleanup,
        ):
            result = service.run(_app(), _account(), ctx)

        assert result.status == "succeeded"
        assert "login_binding_inject" not in ctx.metadata
        # 即便 prepare 炸了, cleanup 依然跑(finally)
        cleanup.assert_called_once()

    def test_no_trigger_id_skips_login_binding_calls(self):
        """无 trigger_id → _prepare_login_binding 早退 None, both helpers 不被调。"""
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        ctx = TriggerContext(trigger_type="schedule", text="hello", metadata={}, timeout=60.0)
        with (
            patch("services.system_triggered_session_service.prepare_for_run") as prepare,
            patch("services.system_triggered_session_service.cleanup_run_scoped_keys") as cleanup,
        ):
            service.run(_app(), _account(), ctx)

        prepare.assert_not_called()
        cleanup.assert_not_called()

    def test_resume_failure_cleans_old_then_prepares_new(self):
        """resume 失败 → 旧 session cleanup 在 fallback 前先调, 新 session prepare 在新 session_id 上,
        finally 不再重复清理旧 session (cleaned_session_ids 守护)。"""
        first = Execution([event("terminal", {"code": "session_not_found", "status": 404})], run_id="run-old")
        second = Execution([event("terminal", {"code": "completed"})], run_id="run-new")
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-new")
        facade.execute_run.side_effect = [first, second]
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        ctx = self._ctx(conversation_key="trigger:tid-1")
        with (
            patch(
                "services.system_triggered_session_service.find_session_by_conversation_key",
                return_value="sess-old",
            ),
            patch(
                "services.system_triggered_session_service.prepare_for_run",
                return_value=Mock(skipped=[], ok=True, active_count=1),
            ) as prepare,
            patch("services.system_triggered_session_service.cleanup_run_scoped_keys") as cleanup,
        ):
            result = service.run(_app(), _account(), ctx)

        assert result.status == "succeeded"
        assert result.session_id == "session-new"

        # prepare 调了 2 次:旧 sess-old 一次, 新 session-new 一次
        prepare_calls = [c.kwargs["session_id"] for c in prepare.call_args_list]
        assert prepare_calls == ["sess-old", "session-new"]

        # cleanup 调了 2 次:fallback 内部清理 sess-old + finally 清理 session-new
        cleanup_calls = [c.kwargs["session_id"] for c in cleanup.call_args_list]
        assert cleanup_calls == ["sess-old", "session-new"]

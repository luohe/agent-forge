from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent, RuntimeRole, RuntimeStreamItem
from models.account import AccountStatus, TenantAccountRole
from models.enums import WorkflowTriggerStatus
from models.offline_login_binding import OfflineLoginBindingScope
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


def _session_factory(db_session=None, dialect="postgresql"):
    db_session = db_session or _db_session()
    # _acquire_trigger_advisory_lock branches on the bind dialect; default to PG so
    # the legacy advisory-lock tests see the transaction-scoped path.
    db_session.get_bind.return_value.dialect.name = dialect
    # MySQL GET_LOCK is connection-scoped; the lock runs on a dedicated connection
    # (session.get_bind().connect()) so GET_LOCK and RELEASE_LOCK hit the same conn
    # across the anchor commit. Expose that connection for assertions.
    db_session.lock_conn = MagicMock()  # type: ignore[attr-defined]
    db_session.get_bind.return_value.connect.return_value = db_session.lock_conn
    # 两阶段审计模型:run() 锁内 add RUNNING 锚点 → 锁外 finalize 用 session.get 取回
    # 同一行做 UPDATE。这里模拟"add 之后 get 能读回同一行(PK=id)"的最小语义,
    # 同时快照每次 add 时的 status 供断言"锚点确实先以 RUNNING 提交"。
    added: list = []
    status_snapshots: list[str] = []

    def _record_add(obj):
        added.append(obj)
        status_snapshots.append(obj.status.value)

    db_session.add.side_effect = _record_add
    db_session.get.side_effect = lambda _model, log_id: next((o for o in added if o.id == log_id), None)
    db_session.added = added  # type: ignore[attr-defined]
    db_session.status_snapshots = status_snapshots  # type: ignore[attr-defined]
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
        # 两阶段审计:锁内 RUNNING 锚点先行,锁外 finalize 回填同一行终态
        assert db_session.status_snapshots == ["running"]
        written = db_session.added[0]
        assert written.status.value == "succeeded"
        assert written.run_id == "run-1"
        assert json.loads(written.outputs) == {"answer": "hello "}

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

        written = db_session.added[0]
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

        written = db_session.added[0]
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

    def test_no_conversation_key_goes_straight_to_new_session(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory()
        service = self._service(facade, factory)

        result = service.run(_app(), _account(), self._ctx(conversation_key=None))

        facade.create_session.assert_called_once()
        assert result.status == "succeeded"
        written = db_session.added[0]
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

        facade.create_session.assert_not_called()
        assert facade.execute_run.call_args.args[1] == "sess-prev"
        assert result.session_id == "sess-prev"
        find_mock.assert_called_once()
        assert find_mock.call_args.kwargs["within_seconds"] == 1800
        written = db_session.added[0]
        assert written.conversation_key == "trigger:tid-1"
        assert written.session_id == "sess-prev"

    def test_conversation_key_no_match_creates_new(self):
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

        facade.create_session.assert_called_once()
        assert result.session_id == "session-1"

    def test_lookup_exception_silently_falls_back_to_new(self):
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

    def test_mysql_uses_get_lock_and_releases_after_commit(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory(dialect="mysql")
        # GET_LOCK returns 1 (acquired) so the run proceeds under the lock.
        db_session.lock_conn.execute.return_value.scalar.return_value = 1
        service = self._service(facade, factory)

        ctx = TriggerContext(
            trigger_type="schedule",
            text="hello",
            metadata={"trigger_id": "tid-42"},
            timeout=60.0,
        )
        service.run(_app(), _account(), ctx)

        get_calls = [c for c in db_session.lock_conn.execute.call_args_list if "GET_LOCK" in str(c.args[0])]
        release_calls = [c for c in db_session.lock_conn.execute.call_args_list if "RELEASE_LOCK" in str(c.args[0])]
        assert get_calls, "expected GET_LOCK call"
        assert release_calls, "expected RELEASE_LOCK call"
        # GET_LOCK name is a bounded hash (MySQL caps lock names at 64 chars) and the
        # timeout is the configured safety valve.
        get_params = get_calls[0].args[1]
        assert len(get_params["name"]) <= 64
        assert get_params["timeout"] == 30
        # Release targets the same lock name that was acquired.
        release_params = release_calls[0].args[1]
        assert release_params["name"] == get_params["name"]
        # Regression: the lock must run on the dedicated connection, never on the
        # session's own pooled connection — otherwise the anchor commit returns the
        # session conn to the pool and RELEASE_LOCK lands on a different conn, leaking
        # the lock (GET_LOCK is connection-scoped).
        session_lock_calls = [
            c
            for c in db_session.execute.call_args_list
            if "GET_LOCK" in str(c.args[0]) or "RELEASE_LOCK" in str(c.args[0])
        ]
        assert not session_lock_calls, "lock must not use the session's pooled connection"
        # The dedicated connection is closed after release (no leak).
        db_session.lock_conn.close.assert_called()

    def test_mysql_lock_timeout_proceeds_unserialized(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, db_session = _session_factory(dialect="mysql")
        # GET_LOCK returns 0 (timeout): the run proceeds without the lock, no release.
        db_session.lock_conn.execute.return_value.scalar.return_value = 0
        service = self._service(facade, factory)

        ctx = TriggerContext(
            trigger_type="schedule",
            text="hello",
            metadata={"trigger_id": "tid-42"},
            timeout=60.0,
        )
        service.run(_app(), _account(), ctx)

        release_calls = [c for c in db_session.lock_conn.execute.call_args_list if "RELEASE_LOCK" in str(c.args[0])]
        assert not release_calls
        # The dedicated connection is still closed on timeout (no leak).
        db_session.lock_conn.close.assert_called()


class TestBridgeLoginBinding:
    """bridge 内调 login_binding prepare 的决策路径(决策:bridge 内调 prepare)。

    patch 点: services.system_triggered_session_service.prepare_for_run
    (bridge 在模块 import 后引用,直接 patch 模块属性即可)。

    TTL 化后 bridge 不再调 cleanup_run_scoped_keys:并发同 session 的多个 run 共享
    同一 run-scoped binding,先收尾的 run 删键会让仍在排队的 run 拿不到注入;
    Redis 键统一靠 ≤15min TTL 自然过期。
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
        with patch("services.system_triggered_session_service.prepare_for_run", return_value=prep) as prepare:
            service.run(_app(), _account(), ctx)

        # prepare 拿到的 session_id 一定是最终生效的 session_id (没有 resume 时即 facade 返回)
        prepare.assert_called_once_with(
            tenant_id="tenant-1",
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id="tid-1",
            session_id="session-1",
        )
        # metadata.login_binding_inject 注入了 active_count
        assert ctx.metadata["login_binding_inject"]["active_count"] == 2
        assert ctx.metadata["login_binding_inject"]["skipped"] == []

    def test_prepare_raises_is_swallowed_and_run_proceeds(self):
        """_prepare_login_binding 吞掉所有 prepare 异常,业务保底 (契约:登录绑定失败不阻塞 trigger)。"""
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        ctx = self._ctx()
        with patch(
            "services.system_triggered_session_service.prepare_for_run",
            side_effect=RuntimeError("redis down"),
        ):
            result = service.run(_app(), _account(), ctx)

        assert result.status == "succeeded"
        assert "login_binding_inject" not in ctx.metadata

    def test_no_trigger_id_skips_login_binding_calls(self):
        """无 trigger_id → _prepare_login_binding 早退 None,prepare 不被调。"""
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = self._service(facade, factory)

        ctx = TriggerContext(trigger_type="schedule", text="hello", metadata={}, timeout=60.0)
        with patch("services.system_triggered_session_service.prepare_for_run") as prepare:
            service.run(_app(), _account(), ctx)

        prepare.assert_not_called()

    def test_resume_failure_reprepares_new_session(self):
        """resume 失败 → 新 session 上以新 session_id 重新 prepare;旧键靠 TTL 过期,不主动删。"""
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
        ):
            result = service.run(_app(), _account(), ctx)

        assert result.status == "succeeded"
        assert result.session_id == "session-new"

        # prepare 调了 2 次:锁外先按 resume 的 sess-old, fallback 后按 session-new
        prepare_calls = [c.kwargs["session_id"] for c in prepare.call_args_list]
        assert prepare_calls == ["sess-old", "session-new"]


class TestBridgeErrorNormalization:
    """决策 C:非 AgentServiceRunError 族异常统一归一 failed result,不透出 bridge。

    未映射的 HTTPStatusError / SessionBusy / RuntimeControlRejected / InstanceUnavailable
    等落在 task 层按 result.status 决策 retry,末次 attempt 落 FAILED 行;裸异常不应
    逃出(旧行为:celery task 死、不重试、无审计行)。
    """

    def _ctx(self, **kwargs):
        defaults = {
            "trigger_type": "schedule",
            "text": "hello",
            "metadata": {"trigger_id": "tid-1"},
            "timeout": 60.0,
        }
        defaults.update(kwargs)
        return TriggerContext(**defaults)

    def test_unmapped_runtime_exception_becomes_failed_result(self):
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-1")
        facade.execute_run.side_effect = RuntimeError("node http 500")
        factory, db_session = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

        result = service.run(_app(), _account(), self._ctx())

        assert result.status == "failed"
        assert result.error is not None
        payload = json.loads(result.error)
        assert payload["code"] == "unexpected_error"
        assert payload["type"] == "RuntimeError"
        assert "node http 500" in payload["message"]
        # 锚点行已从 RUNNING finalize 为 failed,异常不带出 bridge
        written = db_session.added[0]
        assert db_session.status_snapshots == ["running"]
        assert written.status.value == "failed"

    def test_resume_fallback_inner_unmapped_exception_also_normalized(self):
        first = Execution([event("terminal", {"code": "session_not_found", "status": 404})], run_id="run-old")
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-new")
        facade.execute_run.side_effect = [first, RuntimeError("node http 500")]
        factory, db_session = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-old",
        ):
            result = service.run(_app(), _account(), self._ctx(conversation_key="trigger:tid-1"))

        assert result.status == "failed"
        assert json.loads(result.error)["type"] == "RuntimeError"
        written = db_session.added[0]
        assert written.status.value == "failed"


class TestRuntimeInputShape:
    def test_trigger_run_never_requests_ephemeral_actor(self):
        """ephemeral 自回收与紧随其后的 resume 冲突(T1 并发根因),必须不再下发。"""
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

        service.run(
            _app(),
            _account(),
            TriggerContext(trigger_type="schedule", text="hello", metadata={}, timeout=60.0),
        )

        runtime_input = facade.execute_run.call_args.args[2]
        assert runtime_input.ephemeral is False
        assert runtime_input.response_mode == "blocking"
        assert runtime_input.trigger_instruction is None

    def test_run_sends_event_text_and_standing_instruction(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))
        ctx = TriggerContext(
            trigger_type="webhook",
            text='{"body": 1}',
            instruction="总结本次事件。",
            metadata={"trigger_id": "tid-1"},
            conversation_key="webhook:tid-1:1",
            timeout=60.0,
        )

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-prev",
        ):
            service.run(_app(), _account(), ctx)

        runtime_input = facade.execute_run.call_args.args[2]
        assert runtime_input.text == '{"body": 1}'
        assert runtime_input.trigger_instruction == "总结本次事件。"

    def test_blank_instruction_is_forwarded_so_the_runner_can_clear_it(self):
        facade = _facade([event("terminal", {"code": "completed"})])
        factory, _ = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))

        service.run(
            _app(),
            _account(),
            TriggerContext(trigger_type="schedule", text="", instruction="", metadata={}, timeout=60.0),
        )

        runtime_input = facade.execute_run.call_args.args[2]
        assert runtime_input.trigger_instruction == ""

    def test_resume_fallback_keeps_instruction_on_the_new_session(self):
        first = Execution([event("terminal", {"code": "session_not_found", "status": 404})], run_id="run-old")
        second = Execution([event("terminal", {"code": "completed"})], run_id="run-new")
        facade = Mock()
        facade.create_session.return_value = SimpleNamespace(session_id="session-new")
        facade.execute_run.side_effect = [first, second]
        factory, _ = _session_factory()
        service = SystemTriggeredSessionService(facade=facade, session_factory=factory, clock=Mock(return_value=0))
        ctx = TriggerContext(
            trigger_type="webhook",
            text='{"body": 1}',
            instruction="总结本次事件。",
            metadata={"trigger_id": "tid-1"},
            conversation_key="webhook:tid-1:1",
            timeout=60.0,
        )

        with patch(
            "services.system_triggered_session_service.find_session_by_conversation_key",
            return_value="sess-old",
        ):
            service.run(_app(), _account(), ctx)

        first_input = facade.execute_run.call_args_list[0].args[2]
        second_input = facade.execute_run.call_args_list[1].args[2]
        assert first_input.text == '{"body": 1}'
        assert second_input.text == '{"body": 1}'
        assert first_input.trigger_instruction == "总结本次事件。"
        assert second_input.trigger_instruction == "总结本次事件。"

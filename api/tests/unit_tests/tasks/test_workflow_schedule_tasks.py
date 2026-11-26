"""Unit tests for the schedule-trigger dispatch task.

These pin the schedule-side seam onto the shared bridge: plan/app resolution,
owner reuse via ``_resolve_tenant_owner``, ``TriggerContext``/``CeleryMeta``
construction, and the single ``service.run`` call. The bridge itself
(``SystemTriggeredSessionService``) is mocked out; this task's responsibility ends
at handing it the right arguments.
"""

from unittest.mock import MagicMock

from services.system_triggered_session_service import TRIGGER_RESUME_CONTINUATION


def _run(task_module, *, schedule_id, request):
    """Invoke the raw function behind the bind=True task with a mock bound self.

    Celery's ``Task.request`` is a read-only PromiseProxy, so we call the
    underlying ``run`` function directly with a mock ``self`` that carries the
    request we want to assert against.
    """
    fn = task_module.run_schedule_trigger.run.__func__
    self = MagicMock()
    self.request = request
    return fn(self, schedule_id)


def _mock_session_factory(session):
    factory = MagicMock()
    factory.create_session.return_value.__enter__.return_value = session
    factory.create_session.return_value.__exit__.return_value = False
    return factory


def _mock_service(monkeypatch, task_module):
    service = MagicMock()
    monkeypatch.setattr(task_module, "build_system_triggered_session_service", MagicMock(return_value=service))
    return service


def _make_request(task_id="celery-task-id", retries=0):
    request = MagicMock()
    request.id = task_id
    request.retries = retries
    request.delivery_info = {"routing_key": "triggered_workflow_dispatcher"}
    return request


def test_run_schedule_trigger_missing_plan_is_noop(monkeypatch):
    import tasks.workflow_schedule_tasks as task_module

    session = MagicMock()
    session.scalar.return_value = None
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, schedule_id="missing-schedule-id", request=_make_request())

    service.run.assert_not_called()


def test_run_schedule_trigger_missing_app_is_noop(monkeypatch):
    import tasks.workflow_schedule_tasks as task_module

    session = MagicMock()
    session.scalar.return_value = MagicMock(app_id="app-1")
    session.get.return_value = None
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, schedule_id="schedule-1", request=_make_request())

    service.run.assert_not_called()


def test_run_schedule_trigger_runs_once_with_expected_context(monkeypatch):
    import tasks.workflow_schedule_tasks as task_module

    session = MagicMock()
    plan = MagicMock(app_id="app-1", cron_expression="0 9 * * *", timezone="UTC", prompt="", id=1)
    app = MagicMock(tenant_id="tenant-1")
    owner = MagicMock()

    # session 既被用于取 plan, 又被用于反查 trigger (决策 3 R2 hook)。
    # 用 side_effect 区分: 第一次返回 plan, 第二次返回 None (无 binding trigger)。
    session.scalar.side_effect = [plan, None]
    session.get.return_value = app
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    monkeypatch.setattr(task_module, "_resolve_tenant_owner", lambda _session, _tenant_id: owner)
    monkeypatch.setattr(task_module.dify_config, "SCHEDULE_TRIGGER_TIMEOUT", 600)
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, schedule_id="schedule-1", request=_make_request(task_id="celery-task-id", retries=2))

    service.run.assert_called_once()
    args, kwargs = service.run.call_args
    assert args[0] is app
    assert args[1] is owner

    context = args[2]
    assert context.trigger_type == "schedule"
    assert context.text == ""
    assert context.resume_text is None
    # P1: session_id 不在 task 入口预生成, 由 bridge 决定 (resume / 新建)
    assert context.session_id is None
    # 无 binding trigger (scalar side_effect 第二个返回 None) → resolver 兜底 None
    assert context.conversation_key is None
    assert context.continuity_window_seconds == 1800
    assert context.timeout == 600
    assert context.metadata["schedule_id"] == "schedule-1"
    assert context.metadata["cron_expression"] == "0 9 * * *"
    assert context.metadata["timezone"] == "UTC"
    assert "triggered_at" in context.metadata
    # 决策 3 R2 hook: metadata 仍带 trigger_id 供 bridge advisory lock 使用
    assert context.metadata["trigger_id"] == ""

    celery_meta = kwargs["celery_meta"]
    assert celery_meta.task_id == "celery-task-id"
    assert celery_meta.queue_name == "triggered_workflow_dispatcher"
    assert celery_meta.retry_count == 2


def test_run_schedule_trigger_resolves_conversation_key_from_binding(monkeypatch):
    """binding AppTrigger.conversation_key_mode='trigger' → context 拿到 trigger:<id>。"""
    import tasks.workflow_schedule_tasks as task_module

    session = MagicMock()
    plan = MagicMock(app_id="app-1", cron_expression="0 9 * * *", timezone="UTC", prompt="hi", id=1)
    trigger_row = MagicMock(
        id="trigger-9",
        conversation_key_mode="trigger",
        continuity_window_seconds=900,
        conversation_key_extractor=None,
    )

    session.scalar.side_effect = [plan, trigger_row]
    session.get.return_value = MagicMock(tenant_id="tenant-1")
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    monkeypatch.setattr(task_module, "_resolve_tenant_owner", lambda _session, _tenant_id: MagicMock())
    monkeypatch.setattr(task_module.dify_config, "SCHEDULE_TRIGGER_TIMEOUT", 600)
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, schedule_id="schedule-1", request=_make_request())

    context = service.run.call_args.args[2]
    assert context.conversation_key == "trigger:trigger-9"
    assert context.continuity_window_seconds == 900
    assert context.text == "hi"
    assert context.resume_text == TRIGGER_RESUME_CONTINUATION
    assert context.metadata["trigger_id"] == "trigger-9"


def test_run_schedule_trigger_no_mode_passes_none_conversation_key(monkeypatch):
    """binding 存在但 mode=None → resolver 兜底 None, 每次新建 session。"""
    import tasks.workflow_schedule_tasks as task_module

    session = MagicMock()
    plan = MagicMock(app_id="app-1", cron_expression="0 9 * * *", timezone="UTC", prompt="hi", id=1)
    trigger_row = MagicMock(
        id="trigger-9",
        conversation_key_mode=None,
        continuity_window_seconds=None,  # → 兜底 1800
        conversation_key_extractor=None,
    )

    session.scalar.side_effect = [plan, trigger_row]
    session.get.return_value = MagicMock(tenant_id="tenant-1")
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    monkeypatch.setattr(task_module, "_resolve_tenant_owner", lambda _session, _tenant_id: MagicMock())
    monkeypatch.setattr(task_module.dify_config, "SCHEDULE_TRIGGER_TIMEOUT", 600)
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, schedule_id="schedule-1", request=_make_request())

    context = service.run.call_args.args[2]
    assert context.conversation_key is None
    assert context.continuity_window_seconds == 1800

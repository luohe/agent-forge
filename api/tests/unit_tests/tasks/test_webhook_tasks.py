"""Unit tests for the webhook-trigger dispatch task.

The webhook task's responsibility ends at re-resolving the trigger/app,
reconstructing the business text, and calling ``service.run``. It also owns the
retry loop: a failed run raises ``self.retry`` with a 30s countdown except on the
final attempt, where ``log_failure=True`` arms the FAILED audit row. The bridge
itself is mocked out; we assert the ``run`` args and the retry/terminate decision.
"""

import json
from unittest.mock import MagicMock

from services.system_triggered_session_service import TRIGGER_RESUME_CONTINUATION


class _RetryError(Exception):
    pass


def _make_self(request, max_retries=3):
    self = MagicMock()
    self.request = request
    self.max_retries = max_retries
    self.retry = MagicMock(side_effect=_RetryError("retry-requested"))
    return self


def _run(task_module, *, webhook_id, body, query_params, request, max_retries=3):
    """Invoke the raw function behind the bind=True task with a mock bound self."""
    fn = task_module.run_webhook_trigger.run.__func__
    self = _make_self(request, max_retries=max_retries)
    return fn(self, webhook_id, body, query_params)


def _mock_session_factory(session):
    factory = MagicMock()
    factory.create_session.return_value.__enter__.return_value = session
    factory.create_session.return_value.__exit__.return_value = False
    return factory


def _mock_service(monkeypatch, task_module, *, status="succeeded"):
    service = MagicMock()
    service.run.return_value = MagicMock(status=status)
    monkeypatch.setattr(task_module, "build_system_triggered_session_service", MagicMock(return_value=service))
    return service


def _make_request(task_id="celery-task-id", retries=0):
    request = MagicMock()
    request.id = task_id
    request.retries = retries
    request.delivery_info = {"routing_key": "triggered_workflow_dispatcher"}
    return request


def test_run_webhook_trigger_missing_trigger_is_noop(monkeypatch):
    import tasks.webhook_tasks as task_module

    session = MagicMock()
    session.scalar.return_value = None
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, webhook_id="missing-id", body={}, query_params={}, request=_make_request())

    service.run.assert_not_called()


def test_run_webhook_trigger_missing_app_is_noop(monkeypatch):
    import tasks.webhook_tasks as task_module

    session = MagicMock()
    session.scalar.return_value = MagicMock(app_id="app-1")
    session.get.return_value = None
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    service = _mock_service(monkeypatch, task_module)

    _run(task_module, webhook_id="webhook-1", body={}, query_params={}, request=_make_request())

    service.run.assert_not_called()


def _setup_resolved(monkeypatch, task_module):
    session = MagicMock()
    app = MagicMock(tenant_id="tenant-1")
    owner = MagicMock()
    session.scalar.return_value = MagicMock(app_id="app-1", webhook_id="webhook-1")
    session.get.return_value = app
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    monkeypatch.setattr(task_module, "_resolve_tenant_owner", lambda _session, _tenant_id: owner)
    monkeypatch.setattr(task_module.dify_config, "WEBHOOK_TRIGGER_TIMEOUT", 300)
    return session, app, owner


def test_run_success_dispatches_once(monkeypatch):
    import tasks.webhook_tasks as task_module

    _, app, _ = _setup_resolved(monkeypatch, task_module)
    service = _mock_service(monkeypatch, task_module, status="succeeded")
    self = _make_self(_make_request(retries=1))

    fn = task_module.run_webhook_trigger.run.__func__
    fn(self, "webhook-1", {"key": "value"}, {"q": "1"})

    service.run.assert_called_once()
    _, kwargs = service.run.call_args
    assert kwargs["log_failure"] is False  # matched, not terminal
    self.retry.assert_not_called()


def test_failed_nonlast_retries_without_log(monkeypatch):
    import tasks.webhook_tasks as task_module

    _, app, _ = _setup_resolved(monkeypatch, task_module)
    service = _mock_service(monkeypatch, task_module, status="failed")
    self = _make_self(_make_request(retries=0))  # first attempt, 0 < 3

    fn = task_module.run_webhook_trigger.run.__func__
    import pytest

    with pytest.raises(_RetryError):
        fn(self, "webhook-1", {"key": "value"}, {"q": "1"})

    _, kwargs = service.run.call_args
    assert kwargs["log_failure"] is False
    self.retry.assert_called_once_with(countdown=30)


def test_failed_last_attempt_logs_failure(monkeypatch):
    import tasks.webhook_tasks as task_module

    _, app, _ = _setup_resolved(monkeypatch, task_module)
    service = _mock_service(monkeypatch, task_module, status="failed")
    self = _make_self(_make_request(retries=3))  # retries == max_retries

    fn = task_module.run_webhook_trigger.run.__func__
    fn(self, "webhook-1", {"key": "value"}, {"q": "1"})

    _, kwargs = service.run.call_args
    assert kwargs["log_failure"] is True
    self.retry.assert_not_called()


def _setup_resolved_with_trigger(monkeypatch, task_module, trigger_row, *, prompt=""):
    """scalar side_effect:webhook_trigger 命中;再返回 binding trigger_row。"""
    session = MagicMock()
    app = MagicMock(tenant_id="tenant-1")
    owner = MagicMock()
    webhook_trigger = MagicMock(app_id="app-1", webhook_id="webhook-1", prompt=prompt)
    session.scalar.side_effect = [webhook_trigger, trigger_row]
    session.get.return_value = app
    monkeypatch.setattr(task_module, "session_factory", _mock_session_factory(session))
    monkeypatch.setattr(task_module, "_resolve_tenant_owner", lambda _session, _tenant_id: owner)
    monkeypatch.setattr(task_module.dify_config, "WEBHOOK_TRIGGER_TIMEOUT", 300)
    return session, app, owner


def test_run_webhook_extractor_mode_pulls_key_from_body(monkeypatch):
    """webhook extractor DSL: 从 body.user.id 抽取 → conversation_key=webhook:<tid>:u-42。"""
    import tasks.webhook_tasks as task_module

    trigger_row = MagicMock(
        id="trigger-9",
        conversation_key_mode="extract",
        continuity_window_seconds=900,
        conversation_key_extractor={"sources": [{"type": "body", "path": "user.id"}], "fallback": "none"},
    )
    _setup_resolved_with_trigger(monkeypatch, task_module, trigger_row)
    service = _mock_service(monkeypatch, task_module, status="succeeded")

    fn = task_module.run_webhook_trigger.run.__func__
    fn(_make_self(_make_request()), "webhook-1", {"user": {"id": "u-42"}}, {})

    context = service.run.call_args.args[2]
    assert context.conversation_key == "webhook:trigger-9:u-42"
    assert context.continuity_window_seconds == 900
    assert context.session_id is None  # P1: session_id 由 bridge 决定


def test_run_webhook_extractor_fallback_to_trigger(monkeypatch):
    """extract 模式但 body 缺字段 → fallback='trigger' 时退化为 trigger:<tid>。"""
    import tasks.webhook_tasks as task_module

    trigger_row = MagicMock(
        id="trigger-9",
        conversation_key_mode="extract",
        continuity_window_seconds=1800,
        conversation_key_extractor={"sources": [{"type": "body", "path": "user.id"}], "fallback": "trigger"},
    )
    _setup_resolved_with_trigger(monkeypatch, task_module, trigger_row)
    service = _mock_service(monkeypatch, task_module, status="succeeded")

    fn = task_module.run_webhook_trigger.run.__func__
    fn(_make_self(_make_request()), "webhook-1", {"other": "x"}, {})

    context = service.run.call_args.args[2]
    assert context.conversation_key == "trigger:trigger-9"


def test_run_webhook_no_trigger_binding_yields_none_conversation_key(monkeypatch):
    """无 binding AppTrigger 时 (scalar 第二发返回 None) → 兜底 None + 默认窗口。"""
    import tasks.webhook_tasks as task_module

    _setup_resolved_with_trigger(monkeypatch, task_module, None)
    service = _mock_service(monkeypatch, task_module, status="succeeded")

    fn = task_module.run_webhook_trigger.run.__func__
    fn(_make_self(_make_request()), "webhook-1", {"key": "value"}, {})

    context = service.run.call_args.args[2]
    assert context.conversation_key is None
    assert context.continuity_window_seconds == 1800
    assert context.metadata["trigger_id"] == ""  # metadata 兜底空字符串


def test_run_webhook_prompt_is_first_message_only(monkeypatch):
    """提示词与请求体拼进首条消息；续接同一 session 时只保留请求体。"""
    import tasks.webhook_tasks as task_module

    _setup_resolved_with_trigger(monkeypatch, task_module, None, prompt="总结本次回调并给出后续动作。")
    service = _mock_service(monkeypatch, task_module, status="succeeded")

    fn = task_module.run_webhook_trigger.run.__func__
    fn(_make_self(_make_request()), "webhook-1", {"key": "value"}, {"q": "1"})

    context = service.run.call_args.args[2]
    payload = json.dumps({"query": {"q": "1"}, "body": {"key": "value"}}, ensure_ascii=False)
    assert context.text == f"总结本次回调并给出后续动作。\n\n{payload}"
    assert context.resume_text == payload
    assert "总结本次回调" not in context.resume_text


def test_run_webhook_without_prompt_has_no_resume_override(monkeypatch):
    import tasks.webhook_tasks as task_module

    _setup_resolved_with_trigger(monkeypatch, task_module, None, prompt="")
    service = _mock_service(monkeypatch, task_module, status="succeeded")

    fn = task_module.run_webhook_trigger.run.__func__
    fn(_make_self(_make_request()), "webhook-1", {"key": "value"}, {})

    context = service.run.call_args.args[2]
    assert context.resume_text is None
    assert context.text == json.dumps({"query": {}, "body": {"key": "value"}}, ensure_ascii=False)
    assert TRIGGER_RESUME_CONTINUATION not in context.text

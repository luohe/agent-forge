"""Unit tests for the webhook-trigger dispatch task.

The webhook task's responsibility ends at re-resolving the trigger/app,
reconstructing the business text, and calling ``service.run``. It also owns the
retry loop: a failed run raises ``self.retry`` with a 30s countdown except on the
final attempt, where ``log_failure=True`` arms the FAILED audit row. The bridge
itself is mocked out; we assert the ``run`` args and the retry/terminate decision.
"""

from unittest.mock import MagicMock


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

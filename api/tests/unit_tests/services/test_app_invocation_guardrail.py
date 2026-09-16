import time
from unittest.mock import Mock

import pytest

from enums.quota_type import QuotaType
from services import app_invocation_guardrail as guardrail_module
from services.app_invocation_guardrail import AppInvocationGuardrail
from services.errors.app import QuotaExceededError
from services.errors.llm import InvokeRateLimitError


def _app():
    return Mock(id="app-1", tenant_id="tenant-1", max_active_requests=0)


def test_acquire_reserves_and_commits_workflow_quota_when_billing_enabled(monkeypatch):
    charge = Mock()
    rate_limit = Mock()
    rate_limit.enter.return_value = "request-1"
    monkeypatch.setattr(guardrail_module.dify_config, "BILLING_ENABLED", True)
    reserve = Mock(return_value=charge)
    monkeypatch.setattr(guardrail_module.QuotaService, "reserve", reserve)
    monkeypatch.setattr(guardrail_module, "RateLimit", Mock(return_value=rate_limit))

    lease = AppInvocationGuardrail.acquire(_app())

    reserve.assert_called_once_with(QuotaType.WORKFLOW, "tenant-1")
    charge.commit.assert_called_once_with()
    lease.release()
    rate_limit.exit.assert_called_once_with("request-1")


def test_acquire_refunds_quota_when_rate_limit_enter_fails(monkeypatch):
    charge = Mock()
    rate_limit = Mock()
    rate_limit.enter.side_effect = RuntimeError("busy")
    monkeypatch.setattr(guardrail_module.dify_config, "BILLING_ENABLED", True)
    monkeypatch.setattr(guardrail_module.QuotaService, "reserve", Mock(return_value=charge))
    monkeypatch.setattr(guardrail_module, "RateLimit", Mock(return_value=rate_limit))

    with pytest.raises(RuntimeError, match="busy"):
        AppInvocationGuardrail.acquire(_app())

    charge.refund.assert_called_once_with()


def test_acquire_maps_quota_exhaustion_to_invoke_rate_limit(monkeypatch):
    monkeypatch.setattr(guardrail_module.dify_config, "BILLING_ENABLED", True)
    monkeypatch.setattr(
        guardrail_module.QuotaService,
        "reserve",
        Mock(side_effect=QuotaExceededError(feature="workflow", tenant_id="tenant-1", required=1)),
    )

    with pytest.raises(InvokeRateLimitError, match="Agent execution quota"):
        AppInvocationGuardrail.acquire(_app())


def test_lease_refresh_and_release_are_idempotent(monkeypatch):
    rate_limit = Mock()
    rate_limit.enter.return_value = "request-1"
    monkeypatch.setattr(guardrail_module.dify_config, "BILLING_ENABLED", False)
    monkeypatch.setattr(guardrail_module, "RateLimit", Mock(return_value=rate_limit))

    lease = AppInvocationGuardrail.acquire(_app())
    lease.refresh()
    lease.release()
    lease.release()

    rate_limit.touch.assert_called_once_with("request-1")
    rate_limit.exit.assert_called_once_with("request-1")


def test_refresh_thread_keeps_long_running_lease_alive(monkeypatch):
    rate_limit = Mock()
    rate_limit.enter.return_value = "request-1"
    monkeypatch.setattr(guardrail_module.dify_config, "BILLING_ENABLED", False)
    monkeypatch.setattr(guardrail_module, "RateLimit", Mock(return_value=rate_limit))

    lease = AppInvocationGuardrail.acquire(_app())
    lease.start_refresh(interval_seconds=0.01)
    deadline = time.monotonic() + 1
    while rate_limit.touch.call_count == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    lease.release()

    assert rate_limit.touch.call_count >= 1
    assert lease._refresh_thread is not None
    assert not lease._refresh_thread.is_alive()

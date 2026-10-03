from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from services.trigger.webhook_service import WebhookService


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-1", tenant_id="tenant-1")


def _webhook_trigger() -> SimpleNamespace:
    return SimpleNamespace(
        app_id="app-1",
        tenant_id="tenant-1",
        webhook_id="webhook-1",
        created_by="account-1",
    )


def _webhook_data() -> dict:
    return {
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "query_params": {},
        "body": {"k": "v"},
        "files": {},
    }


def _result(status="succeeded", error=None):
    from services.system_triggered_session_service import TriggerRunResult

    return TriggerRunResult(
        session_id="session-1",
        run_id="run-1",
        status=status,
        answer="ok" if status == "succeeded" else "",
        error=error,
        elapsed_time=0.1,
    )


class TestTriggerWorkflowExecution:
    @patch("services.trigger.webhook_service.build_system_triggered_session_service")
    @patch("services.trigger.webhook_service._resolve_tenant_owner")
    @patch("services.trigger.webhook_service.session_factory")
    def _run(
        self,
        session_factory,
        resolve_owner,
        build_service,
        *,
        run_result=None,
        resolve_owner_effect=None,
    ):
        if resolve_owner_effect is not None:
            resolve_owner.side_effect = resolve_owner_effect
        else:
            resolve_owner.return_value = SimpleNamespace(id="owner-1")
        session_factory.create_session.return_value.__enter__.return_value = MagicMock()

        build_service.return_value.run.return_value = run_result or _result()

        result = WebhookService.trigger_workflow_execution(
            _webhook_trigger(), _webhook_data(), app=_app()
        )
        return result, build_service.return_value, resolve_owner

    def test_runs_bridge_with_webhook_context(self):
        result, service, _ = self._run()

        assert result.status == "succeeded"

        service.run.assert_called_once()
        _, _, context = service.run.call_args.args
        assert service.run.call_args.kwargs["celery_meta"] is None
        assert context.trigger_type == "webhook"
        assert context.session_id is None
        assert context.text  # payload serialized into text
        assert context.metadata["webhook_id"] == "webhook-1"
        assert context.metadata["method"] == "POST"

    def test_owner_unavailable_propagates(self):
        from services.agent_service_api_service import AgentServiceRunError

        with pytest.raises(AgentServiceRunError) as exc_info:
            self._run(
                resolve_owner_effect=AgentServiceRunError(
                    "principal_unavailable", "no owner", status=422
                )
            )
        assert exc_info.value.code == "principal_unavailable"


class TestGenerateWebhookResponse:
    def test_success_returns_200_with_answer(self):
        body, status = WebhookService.generate_webhook_response(_result())
        assert status == 200
        assert body["status"] == "success"
        assert body["answer"] == "ok"
        assert body["session_id"] == "session-1"
        assert body["run_id"] == "run-1"

    def test_failed_returns_500_with_error(self):
        body, status = WebhookService.generate_webhook_response(
            _result(status="failed", error='{"code": "provider_error"}')
        )
        assert status == 500
        assert body["status"] == "failed"
        assert "provider_error" in body["error"]
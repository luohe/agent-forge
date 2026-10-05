from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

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
        "query_params": {"q": "1"},
        "body": {"k": "v"},
    }


class TestTriggerWorkflowExecution:
    @patch("tasks.webhook_tasks.run_webhook_trigger.delay")
    def test_dispatches_task_with_webhook_identity_and_payload(self, delay):
        WebhookService.trigger_workflow_execution(
            _webhook_trigger(), _webhook_data(), app=_app()
        )

        delay.assert_called_once_with(
            webhook_id="webhook-1",
            body={"k": "v"},
            query_params={"q": "1"},
        )

    @patch("tasks.webhook_tasks.run_webhook_trigger.delay")
    def test_empty_body_and_query_fall_back_to_dict(self, delay):
        data = _webhook_data()
        data["body"] = {}
        data["query_params"] = {}

        WebhookService.trigger_workflow_execution(
            _webhook_trigger(), data, app=_app()
        )

        delay.assert_called_once_with(
            webhook_id="webhook-1",
            body={},
            query_params={},
        )
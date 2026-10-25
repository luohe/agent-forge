from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from flask import Flask

from controllers.trigger import bp
from services.errors.app import QuotaExceededError
from services.trigger.webhook_service import WebhookService


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp)
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def _webhook_trigger():
    return SimpleNamespace(
        app_id="app-1",
        tenant_id="tenant-1",
        webhook_id="webhook-1",
        created_by="account-1",
    )


def _app():
    return SimpleNamespace(id="app-1", tenant_id="tenant-1")


def _webhook_data():
    return {
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "query_params": {},
        "body": {"k": "v"},
    }


class TestHandleWebhook:
    @patch.object(WebhookService, "trigger_workflow_execution")
    @patch.object(WebhookService, "extract_webhook_data")
    @patch.object(WebhookService, "get_webhook_trigger")
    def test_success_dispatches_and_returns_202(self, get_trigger, extract, trigger_exec, client):
        get_trigger.return_value = (_webhook_trigger(), _app())
        extract.return_value = _webhook_data()
        trigger_exec.return_value = None

        resp = client.post("/triggers/webhook/webhook-1", json={"k": "v"})

        get_trigger.assert_called_once_with("webhook-1")
        trigger_exec.assert_called_once()
        assert resp.status_code == 202
        assert resp.get_json()["status"] == "accepted"

    @patch.object(WebhookService, "trigger_workflow_execution")
    @patch.object(WebhookService, "extract_webhook_data")
    @patch.object(WebhookService, "get_webhook_trigger")
    def test_rate_limited_maps_to_429(self, get_trigger, extract, trigger_exec, client):
        get_trigger.side_effect = QuotaExceededError(feature="trigger", tenant_id="tenant-1", required=1)

        resp = client.post("/triggers/webhook/webhook-1")

        assert resp.status_code == 429
        assert resp.get_json()["status"] == "failed"

    @patch.object(WebhookService, "trigger_workflow_execution")
    @patch.object(WebhookService, "extract_webhook_data")
    @patch.object(WebhookService, "get_webhook_trigger")
    def test_not_found_maps_to_404(self, get_trigger, extract, trigger_exec, client):
        get_trigger.side_effect = ValueError("Webhook not found: webhook-1")

        resp = client.post("/triggers/webhook/webhook-1")

        assert resp.status_code == 404
        assert resp.get_json()["status"] == "failed"


class TestHandleWebhookDebug:
    @patch.object(WebhookService, "trigger_workflow_execution")
    @patch.object(WebhookService, "extract_webhook_data")
    @patch.object(WebhookService, "get_webhook_trigger")
    def test_debug_skips_enabled_check(self, get_trigger, extract, trigger_exec, client):
        get_trigger.return_value = (_webhook_trigger(), _app())
        extract.return_value = _webhook_data()
        trigger_exec.return_value = None

        resp = client.post("/triggers/webhook-debug/webhook-1", json={"k": "v"})

        get_trigger.assert_called_once_with("webhook-1", is_debug=True)
        assert resp.status_code == 202

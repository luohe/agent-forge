"""Tests for core.trigger.utils.endpoint — URL generation."""

from __future__ import annotations

from unittest.mock import patch

import flask
from yarl import URL

from core.trigger.utils import endpoint


class TestGeneratePluginTriggerEndpointUrl:
    def test_builds_correct_url(self):
        with patch.object(endpoint, "base_url", URL("https://api.example.com")):
            url = endpoint.generate_plugin_trigger_endpoint_url("endpoint-123")

        assert url == "https://api.example.com/triggers/plugin/endpoint-123"


class TestGenerateWebhookTriggerEndpoint:
    def test_non_debug_url(self):
        with patch.object(endpoint, "_webhook_base_url", return_value=URL("https://api.example.com")):
            url = endpoint.generate_webhook_trigger_endpoint("sub-456", debug=False)

        assert url == "https://api.example.com/triggers/webhook/sub-456"

    def test_debug_url(self):
        with patch.object(endpoint, "_webhook_base_url", return_value=URL("https://api.example.com")):
            url = endpoint.generate_webhook_trigger_endpoint("sub-456", debug=True)

        assert url == "https://api.example.com/triggers/webhook-debug/sub-456"


class TestWebhookBaseUrl:
    def test_prefers_service_api_url(self):
        with patch.object(endpoint.dify_config, "SERVICE_API_URL", "https://svc.example.com"):
            assert endpoint._webhook_base_url() == URL("https://svc.example.com")

    def test_falls_back_to_console_api_url(self):
        with patch.object(endpoint.dify_config, "SERVICE_API_URL", ""), patch.object(
            endpoint.dify_config, "CONSOLE_API_URL", "https://console.example.com"
        ):
            assert endpoint._webhook_base_url() == URL("https://console.example.com")

    def test_falls_back_to_request_host(self):
        app = flask.Flask(__name__)
        with patch.object(endpoint.dify_config, "SERVICE_API_URL", ""), patch.object(
            endpoint.dify_config, "CONSOLE_API_URL", ""
        ):
            with app.test_request_context(base_url="https://req.example.com"):
                assert endpoint._webhook_base_url() == URL("https://req.example.com")

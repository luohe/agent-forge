from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from services.trigger.trigger_service import TriggerService

ENDPOINT_ID = "123e4567-e89b-42d3-a456-426614174000"


@pytest.fixture
def req():
    # process_endpoint only passes the request downstream to controller.dispatch;
    # a plain object is enough for the unit test.
    return object()


def _subscription(**overrides):
    base = {
        "id": "subscription-1",
        "tenant_id": "tenant-1",
        "provider_id": "provider-1",
        "credential_type": "oauth",
        "credentials": {"token": "encrypted"},
        "endpoint_id": ENDPOINT_ID,
        **overrides,
    }
    obj = SimpleNamespace(**base)
    obj.to_entity = MagicMock(return_value=SimpleNamespace())
    return obj


def _controller():
    controller = MagicMock()
    controller.get_event = MagicMock(return_value=SimpleNamespace())
    controller.dispatch = MagicMock()
    return controller


class TestProcessEndpointCore:
    @patch("services.trigger.trigger_service.dispatch_triggered_workflows_async")
    @patch("services.trigger.trigger_service.TriggerHttpRequestCachingService")
    @patch("services.trigger.trigger_service.TriggerManager")
    @patch("services.trigger.trigger_service.TriggerProviderService")
    @patch("services.trigger.trigger_service.create_trigger_provider_encrypter_for_subscription")
    def test_dispatch_when_events_present(
        self,
        mock_encrypter_factory,
        mock_provider_service,
        mock_manager,
        mock_caching,
        mock_task,
        req,
    ):
        subscription = _subscription()
        mock_provider_service.get_subscription_by_endpoint = MagicMock(return_value=subscription)

        controller = _controller()
        mock_manager.get_trigger_provider = MagicMock(return_value=controller)
        controller.dispatch.return_value = SimpleNamespace(
            user_id="user-1",
            events=["issue.opened"],
            payload={"k": "v"},
            response="ok",
        )

        encrypter = MagicMock()
        encrypter.decrypt.return_value = {"token": "decrypted"}
        mock_encrypter_factory.return_value = (encrypter, None)

        TriggerService.process_endpoint(ENDPOINT_ID, req)

        controller.dispatch.assert_called_once()
        mock_caching.persist_request.assert_called_once()
        mock_caching.persist_payload.assert_called_once()
        mock_task.delay.assert_called_once()
        dispatch_data = mock_task.delay.call_args[0][0]
        assert dispatch_data["tenant_id"] == "tenant-1"
        assert dispatch_data["subscription_id"] == "subscription-1"
        assert dispatch_data["events"] == ["issue.opened"]

    @patch("services.trigger.trigger_service.dispatch_triggered_workflows_async")
    @patch("services.trigger.trigger_service.TriggerManager")
    @patch("services.trigger.trigger_service.TriggerProviderService")
    @patch("services.trigger.trigger_service.create_trigger_provider_encrypter_for_subscription")
    def test_no_events_returns_dispatch_response(
        self, mock_encrypter_factory, mock_provider_service, mock_manager, mock_task, req
    ):
        subscription = _subscription()
        mock_provider_service.get_subscription_by_endpoint = MagicMock(return_value=subscription)

        controller = _controller()
        mock_manager.get_trigger_provider = MagicMock(return_value=controller)
        controller.dispatch.return_value = SimpleNamespace(
            user_id=None,
            events=[],
            payload={},
            response="no-events",
        )

        encrypter = MagicMock()
        encrypter.decrypt.return_value = {}
        mock_encrypter_factory.return_value = (encrypter, None)

        result = TriggerService.process_endpoint(ENDPOINT_ID, req)

        mock_task.delay.assert_not_called()
        assert result == "no-events"

    @patch("services.trigger.trigger_service.TriggerProviderService")
    def test_subscription_missing_returns_none(self, mock_provider_service, req):
        mock_provider_service.get_subscription_by_endpoint = MagicMock(return_value=None)

        result = TriggerService.process_endpoint(ENDPOINT_ID, req)

        assert result is None

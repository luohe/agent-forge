"""Unit tests for EnterpriseMetricHandler."""

import json
from unittest.mock import MagicMock, patch

import pytest

from enterprise.telemetry.contracts import TelemetryCase, TelemetryEnvelope
from enterprise.telemetry.metric_handler import EnterpriseMetricHandler


@pytest.fixture
def mock_redis():
    with patch("enterprise.telemetry.metric_handler.redis_client") as mock:
        yield mock


@pytest.fixture
def sample_envelope():
    return TelemetryEnvelope(
        case=TelemetryCase.APP_CREATED,
        tenant_id="test-tenant",
        event_id="test-event-123",
        payload={"app_id": "app-123", "name": "Test App"},
    )


def test_dispatch_app_created(sample_envelope, mock_redis):
    mock_redis.set.return_value = True

    handler = EnterpriseMetricHandler()
    with patch.object(handler, "_on_app_created") as mock_handler:
        handler.handle(sample_envelope)
        mock_handler.assert_called_once_with(sample_envelope)


def test_dispatch_app_updated(mock_redis):
    mock_redis.set.return_value = True
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_UPDATED,
        tenant_id="test-tenant",
        event_id="test-event-456",
        payload={},
    )

    handler = EnterpriseMetricHandler()
    with patch.object(handler, "_on_app_updated") as mock_handler:
        handler.handle(envelope)
        mock_handler.assert_called_once_with(envelope)


def test_dispatch_app_deleted(mock_redis):
    mock_redis.set.return_value = True
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_DELETED,
        tenant_id="test-tenant",
        event_id="test-event-789",
        payload={},
    )

    handler = EnterpriseMetricHandler()
    with patch.object(handler, "_on_app_deleted") as mock_handler:
        handler.handle(envelope)
        mock_handler.assert_called_once_with(envelope)


def test_all_known_cases_have_handlers(mock_redis):
    mock_redis.set.return_value = True
    handler = EnterpriseMetricHandler()

    for case in TelemetryCase:
        envelope = TelemetryEnvelope(
            case=case,
            tenant_id="test-tenant",
            event_id=f"test-{case.value}",
            payload={},
        )
        handler.handle(envelope)


def test_idempotency_duplicate(sample_envelope, mock_redis):
    mock_redis.set.return_value = None

    handler = EnterpriseMetricHandler()
    with patch.object(handler, "_on_app_created") as mock_handler:
        handler.handle(sample_envelope)
        mock_handler.assert_not_called()


def test_idempotency_first_seen(sample_envelope, mock_redis):
    mock_redis.set.return_value = True

    handler = EnterpriseMetricHandler()
    is_dup = handler._is_duplicate(sample_envelope)

    assert is_dup is False
    mock_redis.set.assert_called_once_with(
        "telemetry:dedup:test-tenant:test-event-123",
        b"1",
        nx=True,
        ex=3600,
    )


def test_idempotency_redis_failure_fails_open(sample_envelope, mock_redis, caplog: pytest.LogCaptureFixture):
    mock_redis.set.side_effect = Exception("Redis unavailable")

    handler = EnterpriseMetricHandler()
    is_dup = handler._is_duplicate(sample_envelope)

    assert is_dup is False
    assert "Redis unavailable for deduplication check" in caplog.text


def test_rehydration_uses_payload(sample_envelope):
    handler = EnterpriseMetricHandler()
    payload = handler._rehydrate(sample_envelope)

    assert payload == {"app_id": "app-123", "name": "Test App"}


def test_rehydration_from_storage():
    """Verify _rehydrate loads payload from object storage via payload_ref."""
    stored_data = {"app_id": "app-stored", "mode": "workflow"}
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_CREATED,
        tenant_id="test-tenant",
        event_id="test-event-fb",
        payload={},
        metadata={"payload_ref": "telemetry/test-tenant/test-event-fb.json"},
    )

    handler = EnterpriseMetricHandler()
    with patch("enterprise.telemetry.metric_handler.storage") as mock_storage:
        mock_storage.load.return_value = json.dumps(stored_data).encode("utf-8")
        payload = handler._rehydrate(envelope)

        assert payload == stored_data
        mock_storage.load.assert_called_once_with("telemetry/test-tenant/test-event-fb.json")


def test_rehydration_storage_failure_emits_degraded_event():
    """Verify _rehydrate emits degraded event when storage load fails."""
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_CREATED,
        tenant_id="test-tenant",
        event_id="test-event-fail",
        payload={},
        metadata={"payload_ref": "telemetry/test-tenant/test-event-fail.json"},
    )

    handler = EnterpriseMetricHandler()
    with (
        patch("enterprise.telemetry.metric_handler.storage") as mock_storage,
        patch("enterprise.telemetry.telemetry_log.emit_metric_only_event") as mock_emit,
    ):
        mock_storage.load.side_effect = Exception("Storage unavailable")
        payload = handler._rehydrate(envelope)

        from enterprise.telemetry.entities import EnterpriseTelemetryEvent

        assert payload == {}
        mock_emit.assert_called_once()
        call_args = mock_emit.call_args
        assert call_args[1]["event_name"] == EnterpriseTelemetryEvent.REHYDRATION_FAILED
        assert "dify.telemetry.error" in call_args[1]["attributes"]


def test_rehydration_emits_degraded_event_on_empty_payload():
    """Verify _rehydrate emits degraded event when payload is empty and no ref exists."""
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_CREATED,
        tenant_id="test-tenant",
        event_id="test-event-empty",
        payload={},
    )

    handler = EnterpriseMetricHandler()
    with patch("enterprise.telemetry.telemetry_log.emit_metric_only_event") as mock_emit:
        payload = handler._rehydrate(envelope)

        from enterprise.telemetry.entities import EnterpriseTelemetryEvent

        assert payload == {}
        mock_emit.assert_called_once()
        call_args = mock_emit.call_args
        assert call_args[1]["event_name"] == EnterpriseTelemetryEvent.REHYDRATION_FAILED
        assert "dify.telemetry.error" in call_args[1]["attributes"]


def test_on_app_created_emits_correct_event(mock_redis):
    mock_redis.set.return_value = True
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_CREATED,
        tenant_id="tenant-123",
        event_id="event-456",
        payload={"app_id": "app-789", "mode": "chat"},
    )

    handler = EnterpriseMetricHandler()
    with (
        patch("extensions.ext_enterprise_telemetry.get_enterprise_exporter") as mock_get_exporter,
        patch("enterprise.telemetry.telemetry_log.emit_metric_only_event") as mock_emit,
    ):
        mock_exporter = MagicMock()
        mock_get_exporter.return_value = mock_exporter

        handler._on_app_created(envelope)

        from enterprise.telemetry.entities import EnterpriseTelemetryEvent

        mock_emit.assert_called_once()
        call_args = mock_emit.call_args
        assert call_args[1]["event_name"] == EnterpriseTelemetryEvent.APP_CREATED
        assert call_args[1]["tenant_id"] == "tenant-123"
        attrs = call_args[1]["attributes"]
        assert attrs["dify.app_id"] == "app-789"
        assert attrs["dify.tenant_id"] == "tenant-123"
        assert attrs["dify.event.id"] == "event-456"
        assert attrs["dify.app.mode"] == "chat"
        assert "dify.app.created_at" in attrs

        from enterprise.telemetry.entities import EnterpriseTelemetryCounter

        mock_exporter.increment_counter.assert_called_once()
        counter_call = mock_exporter.increment_counter.call_args
        assert counter_call[0][0] == EnterpriseTelemetryCounter.APP_CREATED
        assert counter_call[0][1] == 1
        assert counter_call[0][2]["tenant_id"] == "tenant-123"
        assert counter_call[0][2]["app_id"] == "app-789"
        assert counter_call[0][2]["mode"] == "chat"


def test_on_app_updated_emits_correct_event(mock_redis):
    mock_redis.set.return_value = True
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_UPDATED,
        tenant_id="tenant-123",
        event_id="event-456",
        payload={"app_id": "app-789"},
    )

    handler = EnterpriseMetricHandler()
    with (
        patch("extensions.ext_enterprise_telemetry.get_enterprise_exporter") as mock_get_exporter,
        patch("enterprise.telemetry.telemetry_log.emit_metric_only_event") as mock_emit,
    ):
        mock_exporter = MagicMock()
        mock_get_exporter.return_value = mock_exporter

        handler._on_app_updated(envelope)

        from enterprise.telemetry.entities import EnterpriseTelemetryEvent

        mock_emit.assert_called_once()
        call_args = mock_emit.call_args
        assert call_args[1]["event_name"] == EnterpriseTelemetryEvent.APP_UPDATED
        assert call_args[1]["tenant_id"] == "tenant-123"
        attrs = call_args[1]["attributes"]
        assert attrs["dify.app_id"] == "app-789"
        assert attrs["dify.tenant_id"] == "tenant-123"
        assert attrs["dify.event.id"] == "event-456"
        assert "dify.app.updated_at" in attrs

        from enterprise.telemetry.entities import EnterpriseTelemetryCounter

        mock_exporter.increment_counter.assert_called_once()
        counter_call = mock_exporter.increment_counter.call_args
        assert counter_call[0][0] == EnterpriseTelemetryCounter.APP_UPDATED
        assert counter_call[0][1] == 1
        assert counter_call[0][2]["tenant_id"] == "tenant-123"
        assert counter_call[0][2]["app_id"] == "app-789"


def test_on_app_deleted_emits_correct_event(mock_redis):
    mock_redis.set.return_value = True
    envelope = TelemetryEnvelope(
        case=TelemetryCase.APP_DELETED,
        tenant_id="tenant-123",
        event_id="event-456",
        payload={"app_id": "app-789"},
    )

    handler = EnterpriseMetricHandler()
    with (
        patch("extensions.ext_enterprise_telemetry.get_enterprise_exporter") as mock_get_exporter,
        patch("enterprise.telemetry.telemetry_log.emit_metric_only_event") as mock_emit,
    ):
        mock_exporter = MagicMock()
        mock_get_exporter.return_value = mock_exporter

        handler._on_app_deleted(envelope)

        from enterprise.telemetry.entities import EnterpriseTelemetryEvent

        mock_emit.assert_called_once()
        call_args = mock_emit.call_args
        assert call_args[1]["event_name"] == EnterpriseTelemetryEvent.APP_DELETED
        assert call_args[1]["tenant_id"] == "tenant-123"
        attrs = call_args[1]["attributes"]
        assert attrs["dify.app_id"] == "app-789"
        assert attrs["dify.tenant_id"] == "tenant-123"
        assert attrs["dify.event.id"] == "event-456"
        assert "dify.app.deleted_at" in attrs

        from enterprise.telemetry.entities import EnterpriseTelemetryCounter

        mock_exporter.increment_counter.assert_called_once()
        counter_call = mock_exporter.increment_counter.call_args
        assert counter_call[0][0] == EnterpriseTelemetryCounter.APP_DELETED
        assert counter_call[0][1] == 1
        assert counter_call[0][2]["tenant_id"] == "tenant-123"
        assert counter_call[0][2]["app_id"] == "app-789"

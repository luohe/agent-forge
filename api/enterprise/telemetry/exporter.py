"""Enterprise OTEL metric exporter — used by enterprise telemetry metric handlers.

Uses a dedicated MeterProvider instance (independent from ext_otel.py infrastructure).

Initialized once during Flask extension init (single-threaded via ext_enterprise_telemetry.py).
Accessed via ``ext_enterprise_telemetry.get_enterprise_exporter()`` from any thread/process.
"""

import logging
import socket
from typing import cast

from opentelemetry.baggage import get_all
from opentelemetry.baggage.propagation import W3CBaggagePropagator
from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter as GRPCMetricExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter as HTTPMetricExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.semconv._incubating.attributes.host_attributes import (  # type: ignore[import-untyped]
    HOST_NAME,
)
from opentelemetry.semconv.attributes import service_attributes
from opentelemetry.util.types import Attributes, AttributeValue

from configs import dify_config
from enterprise.telemetry.entities import EnterpriseTelemetryCounter

logger = logging.getLogger(__name__)


def is_enterprise_telemetry_enabled() -> bool:
    return bool(dify_config.ENTERPRISE_ENABLED and dify_config.ENTERPRISE_TELEMETRY_ENABLED)


def _parse_otlp_headers(raw: str) -> dict[str, str]:
    ctx = W3CBaggagePropagator().extract({"baggage": raw})
    return {k: v for k, v in get_all(ctx).items() if isinstance(v, str)}


class _ExporterFactory:
    def __init__(self, protocol: str, endpoint: str, headers: dict[str, str], insecure: bool):
        self._protocol = protocol
        self._endpoint = endpoint
        self._headers = headers
        self._grpc_headers = tuple(headers.items()) if headers else None
        self._http_headers = headers or None
        self._insecure = insecure

    def create_metric_exporter(self) -> HTTPMetricExporter | GRPCMetricExporter:
        if self._protocol == "grpc":
            return GRPCMetricExporter(
                endpoint=self._endpoint or None,
                headers=self._grpc_headers,
                insecure=self._insecure,
            )
        metric_endpoint = f"{self._endpoint}/v1/metrics" if self._endpoint else ""
        return HTTPMetricExporter(endpoint=metric_endpoint or None, headers=self._http_headers)


class EnterpriseExporter:
    """Shared OTEL metric exporter for enterprise telemetry.

    ``increment_counter`` emits OTEL metrics at 100% accuracy.
    """

    def __init__(self, config: object) -> None:
        endpoint: str = getattr(config, "ENTERPRISE_OTLP_ENDPOINT", "")
        headers_raw: str = getattr(config, "ENTERPRISE_OTLP_HEADERS", "")
        protocol: str = (getattr(config, "ENTERPRISE_OTLP_PROTOCOL", "http") or "http").lower()
        service_name: str = getattr(config, "ENTERPRISE_SERVICE_NAME", "dify")
        api_key: str = getattr(config, "ENTERPRISE_OTLP_API_KEY", "")

        # Auto-detect TLS: https:// uses secure, everything else is insecure
        insecure = not endpoint.startswith("https://")

        resource = Resource(
            attributes={
                service_attributes.SERVICE_NAME: service_name,
                HOST_NAME: socket.gethostname(),
            }
        )

        headers = _parse_otlp_headers(headers_raw)
        if api_key:
            if "authorization" in headers:
                logger.warning(
                    "ENTERPRISE_OTLP_API_KEY is set but ENTERPRISE_OTLP_HEADERS also contains "
                    "'authorization'; the API key will take precedence."
                )
            headers["authorization"] = f"Bearer {api_key}"
        factory = _ExporterFactory(protocol, endpoint, headers, insecure=insecure)

        metric_exporter = factory.create_metric_exporter()
        self._meter_provider = MeterProvider(
            resource=resource,
            metric_readers=[PeriodicExportingMetricReader(metric_exporter)],
        )
        meter = self._meter_provider.get_meter("dify.enterprise")
        self._counters = {
            EnterpriseTelemetryCounter.APP_CREATED: meter.create_counter("dify.app.created.total", unit="{app}"),
            EnterpriseTelemetryCounter.APP_UPDATED: meter.create_counter("dify.app.updated.total", unit="{app}"),
            EnterpriseTelemetryCounter.APP_DELETED: meter.create_counter("dify.app.deleted.total", unit="{app}"),
        }

    def increment_counter(
        self, name: EnterpriseTelemetryCounter, value: int, labels: dict[str, AttributeValue]
    ) -> None:
        counter = self._counters.get(name)
        if counter:
            counter.add(value, cast(Attributes, labels))

    def shutdown(self) -> None:
        self._meter_provider.shutdown()

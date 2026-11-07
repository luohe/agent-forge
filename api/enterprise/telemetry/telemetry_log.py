"""Structured-log emitter for enterprise telemetry events.

Emits structured JSON log lines.
Picked up by ``StructuredJSONFormatter`` → stdout/Loki/Elastic.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from enterprise.telemetry.entities import EnterpriseTelemetryEvent

logger = logging.getLogger("dify.telemetry")


def emit_telemetry_log(
    *,
    event_name: str | EnterpriseTelemetryEvent,
    attributes: dict[str, Any],
    signal: str = "metric_only",
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """Emit a structured log line for a telemetry event.

    Parameters
    ----------
    event_name:
        Canonical event name, e.g. ``"dify.app.created"``.
    attributes:
        All event-specific attributes (already built by the caller).
    signal:
        ``"metric_only"`` for events with no span.
    tenant_id:
        Tenant identifier (for the ``IdentityContextFilter``).
    user_id:
        User identifier (for the ``IdentityContextFilter``).
    """
    if not logger.isEnabledFor(logging.INFO):
        return
    attrs = {
        "dify.event.name": event_name,
        "dify.event.signal": signal,
        **attributes,
    }

    extra: dict[str, Any] = {"attributes": attrs}

    if tenant_id:
        extra["tenant_id"] = tenant_id
    if user_id:
        extra["user_id"] = user_id

    logger.info("telemetry.%s", signal, extra=extra)


def emit_metric_only_event(
    *,
    event_name: str | EnterpriseTelemetryEvent,
    attributes: dict[str, Any],
    tenant_id: str | None = None,
    user_id: str | None = None,
) -> None:
    emit_telemetry_log(
        event_name=event_name,
        attributes=attributes,
        signal="metric_only",
        tenant_id=tenant_id,
        user_id=user_id,
    )

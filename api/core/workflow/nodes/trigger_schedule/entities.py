"""Stub entities for the removed trigger_schedule workflow node.

Only the type shells are needed so that ``services.trigger.schedule_service``
can import without error.  No real behaviour is provided.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ScheduleConfig(BaseModel):
    """Validated schedule configuration."""

    node_id: str
    cron_expression: str
    timezone: str = "UTC"


class SchedulePlanUpdate(BaseModel):
    """Optional fields for updating an existing schedule plan."""

    node_id: str | None = None
    cron_expression: str | None = None
    timezone: str | None = None


class VisualConfig(BaseModel):
    """Visual-mode schedule settings (hourly / daily / weekly / monthly)."""

    on_minute: int | None = None
    time: str | None = None
    weekdays: list[str] | None = None
    monthly_days: list[Any] | None = None


class TriggerScheduleNodeData(BaseModel):
    """Data block inside a schedule trigger node config."""

    mode: str = "cron"
    timezone: str = "UTC"
    cron_expression: str | None = None
    frequency: str | None = None
    visual_config: dict[str, Any] | None = None

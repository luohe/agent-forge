"""Stub entities for the removed workflow service layer."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class WebhookTriggerData(BaseModel):
    """Data payload for triggering a workflow via webhook."""

    app_id: str
    workflow_id: str
    root_node_id: str
    inputs: dict[str, Any] = {}
    tenant_id: str

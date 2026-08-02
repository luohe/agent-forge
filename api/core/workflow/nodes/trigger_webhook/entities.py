"""Stub entities for the removed trigger_webhook workflow node.

Only the type shells are needed so that ``services.trigger.webhook_service``
can import without error.  No real behaviour is provided.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel

from graphon.variables.types import SegmentType


class ContentType(StrEnum):
    """Content types supported by webhook triggers."""

    JSON = "application/json"
    FORM_URLENCODED = "application/x-www-form-urlencoded"
    FORM_DATA = "multipart/form-data"
    TEXT = "text/plain"
    BINARY = "application/octet-stream"


class HttpMethod(StrEnum):
    """HTTP methods supported by webhook triggers."""

    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"


class WebhookParameter(BaseModel):
    """A single header or query-string parameter definition."""

    name: str = ""
    type: SegmentType | str = SegmentType.STRING
    required: bool = False


class WebhookBodyParameter(BaseModel):
    """A single body parameter definition."""

    name: str = ""
    type: SegmentType | str = SegmentType.STRING
    required: bool = False


class WebhookData(BaseModel):
    """Top-level data block inside a webhook trigger node config."""

    method: HttpMethod = HttpMethod.POST
    content_type: ContentType = ContentType.JSON
    headers: list[WebhookParameter] = []
    params: list[WebhookParameter] = []
    body: list[WebhookBodyParameter] = []
    status_code: int = 200
    response_body: str | None = None

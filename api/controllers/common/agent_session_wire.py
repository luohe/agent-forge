"""Agent session SSE wire encoder shared by the Console (Preview) and Web
(Published) surfaces.

Both surfaces stream the same neutral :class:`RuntimeEvent` from the shared
session runtime, and the front-end decodes a single SSE contract
(``parseSessionEvent``). This module is the one place that translates a
``RuntimeEvent`` into that wire shape, so the two controllers cannot drift into
divergent event names / payload layouts (which would silently strand one
surface's events in the client). It is presentation-only: no DB, no runtime, no
transport — a pure function over the application-layer contract.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, RootModel, field_validator

from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent
from fields.base import ResponseModel

MAX_MESSAGE_TEXT_BYTES = 64 * 1024
UPLOAD_ID_PATTERN = r"^[A-Za-z0-9_-]{32,128}$"
ATTACHMENT_UPLOAD_PARAMS = {
    "file": {
        "in": "formData",
        "required": True,
        "type": "file",
        "description": "Exactly one attachment file.",
    }
}


class AgentMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: UUID4
    text: str = ""
    upload_ids: list[Annotated[str, Field(pattern=UPLOAD_ID_PATTERN)]] = Field(
        default_factory=list,
        max_length=5,
        description="Ordered unique temporary attachment upload identifiers.",
    )

    @field_validator("upload_ids")
    @classmethod
    def validate_unique_upload_ids(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("upload_ids must not contain duplicates")
        return value


def message_text_exceeds_limit(payload: AgentMessagePayload) -> bool:
    return len(payload.text.encode("utf-8")) > MAX_MESSAGE_TEXT_BYTES


class AttachmentContentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    download: Literal["true", "false"] = "false"


class AttachmentUploadResponse(ResponseModel):
    upload_id: str = Field(pattern=UPLOAD_ID_PATTERN)
    name: str
    media_type: str
    size: int = Field(ge=0)
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    expires_at: int = Field(default=0, ge=0)


class AgentMessageAckResponse(ResponseModel):
    accepted: bool
    session_id: str
    client_message_id: str
    run_id: str | None = None


class AttachmentErrorResponse(ResponseModel):
    code: str
    message: str
    status: int


class ConsoleSessionCreatedResponse(ResponseModel):
    """Current Console create body. Web create still returns the wider summary."""

    session_id: str


class SessionConfigIdentityResponse(ResponseModel):
    role: str
    source_kind: str
    source_id: str
    version: str
    fingerprint: str


class WebSessionCreatedResponse(ResponseModel):
    """Current Web create body, including the runtime config identity."""

    session_id: str
    config_identity: SessionConfigIdentityResponse
    title: str | None = None
    status: str = "active"


class AgentSessionListItemResponse(ResponseModel):
    """Node session row. ``updated_at`` is the SDK last-modified time in epoch milliseconds."""

    session_id: str
    title: str = ""
    updated_at: int = 0


class AgentSessionListResponse(RootModel[list[AgentSessionListItemResponse]]):
    root: list[AgentSessionListItemResponse]


class ConsoleSessionDetailResponse(ResponseModel):
    session_id: str
    instance_status: str
    messages: list[dict[str, Any]]


class WebSessionDetailResponse(ConsoleSessionDetailResponse):
    config_identity: SessionConfigIdentityResponse


class SessionAcceptedResponse(ResponseModel):
    accepted: bool


class WebSessionStopResponse(ResponseModel):
    accepted: bool
    session_id: str
    client_message_id: str
    run_id: str | None = None


class SessionResolveResponse(ResponseModel):
    accepted: bool
    request_id: str


# Neutral runtime event type -> front-end SSE event name. ``terminal`` is
# resolved separately (success vs failure) because it depends on the payload.
_EVENT_NAME: dict[str, str] = {
    "accepted": "message_accepted",
    "committed": "message_committed",
    "text": "message",
    "thinking": "thinking",
    "tool": "agent_thought",
    "system": "system",
    "interaction_required": "interaction_required",
    "interaction_resolved": "interaction_resolved",
    "runtime_state": "runtime_state",
}


def encode_session_event(event: RuntimeEvent) -> dict[str, Any]:
    """Flatten a ``RuntimeEvent`` into the front-end SSE frame.

    The payload fields are laid down first (so ``answer`` / tool fields sit at
    the top level the client reads), then the common envelope overwrites the
    reserved keys. A ``terminal`` becomes ``message_end`` on a clean completion
    and ``error`` otherwise, matching the client's terminal handling.
    """
    if event.type == "terminal":
        event_name = "message_end" if event.payload.get("code") == "completed" else "error"
    else:
        event_name = _EVENT_NAME[event.type]

    wire = dict(event.payload)
    wire.update(
        {
            "event": event_name,
            "session_id": event.session_id,
            "sdk_session_id": event.sdk_session_id,
            "run_id": event.run_id,
            "sequence": event.sequence,
            "sdk_uuid": event.event_id,
        }
    )
    return wire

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

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, RootModel, field_validator

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionCounts,
    AgentSessionGroup,
    AgentSessionPage,
    AgentSessionSummary,
    ClearArchivedResult,
    NewGroupFromSessionResult,
)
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
    # First-message group placement: a group-scoped draft carries the target
    # group id on its first send; the server re-validates it against the trusted
    # scope. Absent → the row lands in Ungrouped (group_id=None).
    group_id: str | None = Field(
        default=None,
        description="Optional group id for the first message of a group-scoped draft.",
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


class SessionCreatedResponse(ResponseModel):
    """Draft-create body for both surfaces: a pre-allocated session id only."""

    session_id: str


class AgentSessionListItemResponse(ResponseModel):
    """Node session row. ``updated_at`` is the SDK last-modified time in epoch milliseconds."""

    session_id: str
    title: str = ""
    updated_at: int = 0


class AgentSessionListResponse(RootModel[list[AgentSessionListItemResponse]]):
    root: list[AgentSessionListItemResponse]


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


# ---------------------------------------------------------------------------
# Session management wire shapes (接口契约 §3 / §6). ``revision`` is an opaque
# string on the wire (the Catalog integer is a controller concern); datetimes
# are RFC 3339 UTC strings.
# ---------------------------------------------------------------------------


def _iso_utc(value: datetime) -> str:
    """Serialize a (naive) UTC datetime as RFC 3339."""
    if value.tzinfo is None:
        return value.isoformat() + "Z"
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class AgentSessionSummaryResponse(ResponseModel):
    id: str
    title: str
    status: str
    run_status: str
    group_id: str | None = None
    unread: bool = False
    revision: str
    last_activity_at: str
    created_at: str
    updated_at: str
    archived_at: str | None = None
    auto_archived: bool | None = None
    transcript_status: str


class AgentSessionCountsResponse(ResponseModel):
    active_count: int = 0
    ungrouped_count: int = 0
    archived_count: int = 0


class AgentSessionPageResponse(ResponseModel):
    items: list[AgentSessionSummaryResponse]
    next_cursor: str | None = None
    has_more: bool = False
    counts: AgentSessionCountsResponse


class AgentSessionGroupResponse(ResponseModel):
    id: str
    name: str
    revision: str
    session_count: int
    created_at: str
    updated_at: str


class AgentSessionGroupListResponse(ResponseModel):
    items: list[AgentSessionGroupResponse]
    counts: AgentSessionCountsResponse


class ClearArchivedResultResponse(ResponseModel):
    deleted: int
    skipped_running: int


class NewGroupFromSessionResponse(ResponseModel):
    group: AgentSessionGroupResponse
    session: AgentSessionSummaryResponse


class AgentSessionDetailResponse(ResponseModel):
    """Breaking detail shape (§6): ``{session_id, session, messages}``.

    ``session`` is ``None`` for a draft (no Catalog row yet) — the transcript
    is the sole message source and a draft has no messages either.
    """

    session_id: str
    session: AgentSessionSummaryResponse | None = None
    messages: list[dict[str, Any]]


def agent_session_summary_to_wire(summary: AgentSessionSummary) -> AgentSessionSummaryResponse:
    return AgentSessionSummaryResponse(
        id=summary.id,
        title=summary.title,
        status=summary.status.value,
        run_status=summary.run_status.value,
        group_id=summary.group_id,
        unread=summary.unread,
        revision=str(summary.revision),
        last_activity_at=_iso_utc(summary.last_activity_at),
        created_at=_iso_utc(summary.created_at),
        updated_at=_iso_utc(summary.updated_at),
        archived_at=_iso_utc(summary.archived_at) if summary.archived_at is not None else None,
        auto_archived=summary.auto_archived,
        transcript_status=summary.transcript_status,
    )


def agent_session_counts_to_wire(counts: AgentSessionCounts) -> AgentSessionCountsResponse:
    return AgentSessionCountsResponse(
        active_count=counts.active_count,
        ungrouped_count=counts.ungrouped_count,
        archived_count=counts.archived_count,
    )


def agent_session_group_to_wire(group: AgentSessionGroup) -> AgentSessionGroupResponse:
    return AgentSessionGroupResponse(
        id=group.id,
        name=group.name,
        revision=str(group.revision),
        session_count=group.session_count,
        created_at=_iso_utc(group.created_at),
        updated_at=_iso_utc(group.updated_at),
    )


def agent_session_page_to_wire(page: AgentSessionPage) -> AgentSessionPageResponse:
    return AgentSessionPageResponse(
        items=[agent_session_summary_to_wire(item) for item in page.items],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
        counts=agent_session_counts_to_wire(page.counts),
    )


def agent_session_group_list_to_wire(groups) -> AgentSessionGroupListResponse:
    return AgentSessionGroupListResponse(
        items=[agent_session_group_to_wire(group) for group in groups.items],
        counts=agent_session_counts_to_wire(groups.counts),
    )


def clear_archived_to_wire(result: ClearArchivedResult) -> ClearArchivedResultResponse:
    return ClearArchivedResultResponse(
        deleted=result.deleted,
        skipped_running=result.skipped_running,
    )


def new_group_from_session_to_wire(result: NewGroupFromSessionResult) -> NewGroupFromSessionResponse:
    return NewGroupFromSessionResponse(
        group=agent_session_group_to_wire(result.group),
        session=agent_session_summary_to_wire(result.session),
    )


def agent_session_detail_to_wire(detail: dict[str, Any]) -> AgentSessionDetailResponse:
    """Convert the service's ``{session_id, session|None, messages}`` to wire."""
    session = detail.get("session")
    return AgentSessionDetailResponse(
        session_id=detail["session_id"],
        session=agent_session_summary_to_wire(session) if session is not None else None,
        messages=detail.get("messages") or [],
    )

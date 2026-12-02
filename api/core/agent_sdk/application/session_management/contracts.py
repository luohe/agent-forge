"""Backend-neutral contracts for Agent Session Management.

These DTOs are the in-memory shape of the Catalog. They are deliberately free
of SQL and HTTP concerns; adapters translate model rows into these and
controllers translate these into wire shapes. ``revision`` is an integer here
(the opaque wire ``revision`` string is a controller concern).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import unicodedata
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

DEFAULT_SESSION_TITLE = "未命名会话"
_CURSOR_VERSION = 1


def normalize_title(title: str) -> str:
    """Fixed-version title/name normalization for search projection and grouping.

    At minimum: Unicode NFKC (full-width -> half-width), strip surrounding
    whitespace, and case-fold. Case-insensitive *matching* is additionally
    provided by the MySQL ``utf8mb4_general_ci`` collation; the fold here keeps
    the stored projection deterministic across collations.
    """
    return unicodedata.normalize("NFKC", title).strip().casefold()


_AUTO_TITLE_MAX_LENGTH = 255


def derive_auto_title(text: str | None) -> str | None:
    """Derive a display auto-title from the first user message.

    NFKC-normalize (full-width -> half-width), strip, and truncate to the title
    column width. Unlike :func:`normalize_title` (the case-folded search
    projection), this preserves case for display. Empty/``None`` text yields
    ``None`` so the Catalog keeps its default untitled label.
    """
    if not text:
        return None
    cleaned = unicodedata.normalize("NFKC", text).strip()
    if not cleaned:
        return None
    return cleaned[:_AUTO_TITLE_MAX_LENGTH]


class AgentSessionStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETING = "deleting"


class RunStatus(StrEnum):
    """Display-only runtime projection; never persisted in the Catalog."""

    IDLE = "idle"
    RUNNING = "running"
    UNKNOWN = "unknown"


class GroupFilter(StrEnum):
    """How ``group_id`` participates in a session list query."""

    ALL = "all"
    UNGROUPED = "ungrouped"
    GROUP = "group"


class SessionScope(BaseModel):
    """Trusted authorization boundary for every Catalog query and mutation."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    app_id: str
    runtime_role: RuntimeRole


class AgentSessionSummary(BaseModel):
    """Display projection of one Catalog session."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    status: AgentSessionStatus
    run_status: RunStatus = RunStatus.UNKNOWN
    group_id: str | None = None
    unread: bool = False
    revision: int
    last_activity_at: datetime
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None = None
    auto_archived: bool | None = None
    transcript_status: Literal["available", "missing", "corrupt"] = "available"


class AgentSessionGroup(BaseModel):
    """Display projection of one shared group."""

    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    revision: int
    session_count: int
    created_at: datetime
    updated_at: datetime


class AgentSessionCounts(BaseModel):
    """Authoritative Catalog aggregations for one scope (never derived from a page).

    Only the two partition-level counts the sidebar actually renders: Ungrouped
    (active, no group) and Archived. The "active" total is derivable and had no
    consumer, so it is not projected here.
    """

    model_config = ConfigDict(frozen=True)

    ungrouped_count: int = 0
    archived_count: int = 0


class AgentSessionPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: list[AgentSessionSummary]
    next_cursor: str | None = None
    has_more: bool = False
    counts: AgentSessionCounts


class AgentSessionGroupList(BaseModel):
    model_config = ConfigDict(frozen=True)

    items: list[AgentSessionGroup]
    counts: AgentSessionCounts


class ClearArchivedResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    deleted: int
    skipped_running: int


class NewGroupFromSessionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    group: AgentSessionGroup
    session: AgentSessionSummary


class DeleteManyResult(BaseModel):
    """Node batch-delete outcome keyed by session id."""

    model_config = ConfigDict(frozen=True)

    deleted: list[str]
    busy: list[str]


class SessionCursor(BaseModel):
    """Opaque keyset-pagination cursor.

    Binds the schema version, scope, lifecycle, normalized filters and the
    ``(last_activity_at, id)`` boundary so a cursor cannot be replayed against a
    different scope/filter. Encoding appends an HMAC when a secret is supplied.
    """

    model_config = ConfigDict(frozen=True)

    version: int = _CURSOR_VERSION
    tenant_id: str
    app_id: str
    runtime_role: RuntimeRole
    lifecycle: AgentSessionStatus
    query: str | None = None
    group_filter: GroupFilter = GroupFilter.ALL
    group_id: str | None = None
    unread: bool | None = None
    last_activity_at: datetime
    id: str

    def matches(self, other: SessionCursor) -> bool:
        """True when ``other`` describes the same scope + filters (version implied)."""
        return (
            self.version == other.version
            and self.tenant_id == other.tenant_id
            and self.app_id == other.app_id
            and self.runtime_role == other.runtime_role
            and self.lifecycle == other.lifecycle
            and self.query == other.query
            and self.group_filter == other.group_filter
            and self.group_id == other.group_id
            and self.unread == other.unread
        )


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    padding = "=" * (-len(raw) % 4)
    return base64.urlsafe_b64decode(raw + padding)


def _sign(payload: str, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def encode_session_cursor(cursor: SessionCursor, secret: str | None = None) -> str:
    payload = cursor.model_dump_json()
    body = _b64url_encode(payload.encode("utf-8"))
    if secret is None:
        return body
    return f"{body}.{_sign(payload, secret)}"


def decode_session_cursor(raw: str, secret: str | None = None) -> SessionCursor:
    if secret is not None:
        body, _, signature = raw.rpartition(".")
        if not signature:
            raise ValueError("unsigned cursor")
        expected = _sign(_b64url_decode(body).decode("utf-8"), secret)
        if not hmac.compare_digest(expected, signature):
            raise ValueError("cursor signature mismatch")
    else:
        body = raw
    try:
        payload: dict[str, Any] = json.loads(_b64url_decode(body).decode("utf-8"))
        cursor = SessionCursor.model_validate(payload)
    except Exception as error:
        raise ValueError("unparseable cursor") from error
    if cursor.version != _CURSOR_VERSION:
        raise ValueError("unsupported cursor version")
    return cursor

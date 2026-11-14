"""Agent Session management catalog models.

Authoritative data contract:
``docs/action/需求开发/03-TRD/agent-session-management-data.md``.

A lightweight Catalog tracks the *management* identity of a Claude Agent SDK
session: authorization scope (tenant + app + runtime role), lifecycle, title,
grouping, unread flag and delete-consistency state. The Claude Transcript is the
sole message source and is never copied into these tables; the Workspace is
never created/cleared/deleted by any of these mutations.
"""

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from core.agent_sdk.application.session_management.contracts import (
    DEFAULT_SESSION_TITLE,
    normalize_title,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from libs.datetime_utils import naive_utc_now

from .base import Base, DefaultFieldsMixin
from .types import EnumText, StringUUID


class SessionLifecycle(StrEnum):
    """Management lifecycle of one Catalog session.

    ``deleting`` is a transient consistency state reached only from ``archived``;
    it is not a user-visible view — while in it, every ordinary operation except
    a delete retry is refused.
    """

    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETING = "deleting"


class TranscriptStatus(StrEnum):
    """SDK-synced readability state of the unique Claude Transcript.

    Purely diagnostic; it never drives the business ``lifecycle``.
    """

    AVAILABLE = "available"
    MISSING = "missing"
    CORRUPT = "corrupt"


class AgentSession(Base):
    """Management Catalog for one Claude Agent SDK session.

    ``id`` is the platform session ID and *is* the SDK session ID (a platform
    uuid4 forced onto the SDK via CLI ``--session-id``); no binding/generation
    table exists. The domain layer treats it as an opaque string of width 255 to
    leave room for future SDK formats. ``run_status`` is deliberately NOT a
    column — it is a read-only projection from the runtime plane, overlaid at
    read time and never persisted.
    """

    __tablename__ = "agent_sessions"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="agent_session_pkey"),
        # Scope-keyed uniqueness assertion (data TRD §2.2). Redundant with the PK
        # on ``id`` but kept to document that a session identity is always
        # resolved within tenant + app + runtime_role.
        sa.UniqueConstraint("tenant_id", "app_id", "runtime_role", "id", name="agent_session_scope_id_unique"),
        # Activity-list keyset pagination: (last_activity_at DESC, id DESC).
        # Declared ascending; MySQL 8 / PostgreSQL serve the descending keyset
        # order via a backward index scan, so no physical DESC index is needed.
        Index(
            "agent_session_scope_lifecycle_activity_idx",
            "tenant_id",
            "app_id",
            "runtime_role",
            "lifecycle",
            "last_activity_at",
            "id",
        ),
        # Group-filtered activity-list pagination.
        Index(
            "agent_session_scope_lifecycle_group_activity_idx",
            "tenant_id",
            "app_id",
            "runtime_role",
            "lifecycle",
            "group_id",
            "last_activity_at",
            "id",
        ),
        # Substring title search over the normalized projection (LIKE '%q%').
        Index(
            "agent_session_scope_lifecycle_title_idx",
            "tenant_id",
            "app_id",
            "runtime_role",
            "lifecycle",
            "normalized_effective_title",
        ),
    )

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    # Origin/diagnostic only; never used for authorization.
    agent_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    runtime_role: Mapped[RuntimeRole] = mapped_column(
        EnumText(RuntimeRole, length=16),
        nullable=False,
        default=RuntimeRole.PREVIEW,
        server_default=sa.text("'preview'"),
    )
    lifecycle: Mapped[SessionLifecycle] = mapped_column(
        EnumText(SessionLifecycle, length=16),
        nullable=False,
        default=SessionLifecycle.ACTIVE,
        server_default=sa.text("'active'"),
    )
    group_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    unread: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa.text("0")
    )
    auto_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    custom_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    effective_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default=DEFAULT_SESSION_TITLE
    )
    normalized_effective_title: Mapped[str] = mapped_column(
        String(255), nullable=False, default=normalize_title(DEFAULT_SESSION_TITLE)
    )
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=sa.text("1")
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=naive_utc_now,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    auto_archived: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    transcript_status: Mapped[TranscriptStatus] = mapped_column(
        EnumText(TranscriptStatus, length=16),
        nullable=False,
        default=TranscriptStatus.AVAILABLE,
        server_default=sa.text("'available'"),
    )
    delete_started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delete_last_error: Mapped[str | None] = mapped_column(String(512), nullable=True)
    # Audit only; never used for authorization or per-actor unread splitting.
    created_by_type: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_id: Mapped[str] = mapped_column(String(255), nullable=False)
    last_actor_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_actor_id: Mapped[str | None] = mapped_column(String(255), nullable=True)


class AgentSessionGroup(DefaultFieldsMixin, Base):
    """Shared session grouping within one app + runtime role scope.

    Claude Agent SDK has no native group, so groups live entirely in the
    relational Catalog. ``group_id IS NULL`` means Ungrouped and ``lifecycle =
    archived`` is a status view — neither is represented by a group row. There is
    no session/group reorder and no server-side per-user collapse preference.
    """

    __tablename__ = "agent_session_groups"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="agent_session_group_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", "runtime_role", "id", name="agent_session_group_scope_id_unique"),
        sa.UniqueConstraint(
            "tenant_id", "app_id", "runtime_role", "normalized_name", name="agent_session_group_scope_name_unique"
        ),
        Index(
            "agent_session_group_scope_created_idx",
            "tenant_id",
            "app_id",
            "runtime_role",
            "created_at",
            "id",
        ),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    runtime_role: Mapped[RuntimeRole] = mapped_column(
        EnumText(RuntimeRole, length=16),
        nullable=False,
        default=RuntimeRole.PREVIEW,
        server_default=sa.text("'preview'"),
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(100), nullable=False)
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=sa.text("1")
    )
    created_by_type: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by_id: Mapped[str] = mapped_column(String(255), nullable=False)
    last_actor_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_actor_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

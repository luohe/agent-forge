"""Application-owned ports for Agent Session Management.

The inner use cases depend only on these protocols; SQLAlchemy, the Node HTTP
client and any transcript file I/O live in outer adapters. Repository methods
that must be atomic (delete group, new group from session) are expressed as
single coarse methods so the adapter owns the transaction boundary.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Protocol

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionCounts,
    AgentSessionGroup,
    AgentSessionSummary,
    DeleteManyResult,
    GroupFilter,
    RunStatus,
    SessionScope,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal


class SessionCatalogRepository(Protocol):
    """Durable Catalog reads and revision-CAS mutations for one scope."""

    def get(self, scope: SessionScope, session_id: str) -> AgentSessionSummary | None: ...

    def list_page(
        self,
        scope: SessionScope,
        *,
        lifecycle: str,
        limit: int,
        query: str | None = None,
        group_filter: GroupFilter = GroupFilter.ALL,
        group_id: str | None = None,
        unread: bool | None = None,
        after_activity: datetime | None = None,
        after_id: str | None = None,
    ) -> list[AgentSessionSummary]:
        """Return up to ``limit + 1`` rows ordered by (last_activity_at DESC, id DESC)."""
        ...

    def counts(self, scope: SessionScope) -> AgentSessionCounts: ...

    def ensure_first_message(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        principal: RuntimePrincipal,
        group_id: str | None,
        agent_id: str | None = None,
        auto_title: str | None = None,
        now: datetime,
    ) -> AgentSessionSummary:
        """Insert the Catalog row on first send (active, revision=1), or return the
        existing row when a concurrent first send already won the unique-key race.

        ``auto_title`` (already normalized/truncated by the facade) is written
        only on the insert path; an existing row is never touched, so a later
        message cannot overwrite the first-message title."""
        ...

    def update_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        *,
        principal: RuntimePrincipal | None,
        now: datetime,
        changes: dict[str, object],
    ) -> AgentSessionSummary | None:
        """Apply ``changes``, bump revision and audit; None means revision conflict.

        ``principal`` may be None for system-driven mutations (auto-archive) where
        no user actor exists; ``last_actor`` is then left unset.
        """
        ...

    def transition_to_deleting_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        *,
        principal: RuntimePrincipal,
        started_at: datetime,
        last_error: str | None = None,
    ) -> AgentSessionSummary | None: ...

    def delete_row(self, scope: SessionScope, session_id: str) -> None: ...

    def list_archived(self, scope: SessionScope) -> list[AgentSessionSummary]: ...

    def delete_rows_deleting(self, scope: SessionScope, session_ids: list[str]) -> int:
        """Best-effort batch physical delete of rows frozen into ``deleting``.

        Returns the number of rows actually removed; ids whose row no longer
        matches ``deleting`` (e.g. already removed by a concurrent retry) are
        simply skipped."""
        ...

    def restore_deleting_to_archived(self, scope: SessionScope, session_ids: list[str], *, now: datetime) -> int:
        """Put unconfirmed ``deleting`` rows back on the archived list.

        Only rows still in ``deleting`` move. Returns how many were restored.
        """
        ...

    def archive_expired_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        *,
        cutoff: datetime,
        now: datetime,
    ) -> AgentSessionSummary | None:
        """Conditional auto-archive: one UPDATE guarded on revision *and*
        ``last_activity_at < cutoff``.

        The ``last_activity_at`` guard is the safety that the revision-CAS alone
        cannot provide, because the activity-sync path advances
        ``last_activity_at`` without bumping ``revision``. A session that got a
        message between the candidate SELECT and this UPDATE therefore misses the
        CAS and stays active. Returns None on any guard miss."""
        ...

    def bump_activity(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        event_time: datetime,
        auto_title: str | None = None,
        transcript_status: str | None = None,
    ) -> AgentSessionSummary | None:
        """Advance ``last_activity_at`` via GREATEST and project SDK metadata.

        Never resurrects archived/deleting rows and never touches lifecycle,
        group_id, unread or custom_title. Returns None when the row is gone.
        """
        ...

    def sync_auto_title(
        self,
        scope: SessionScope,
        session_id: str,
        auto_title: str,
    ) -> AgentSessionSummary | None:
        """Refresh only the auto-title (SDK summary) without touching activity.

        Never bumps ``last_activity_at`` or ``revision``, and never overwrites a
        user-set ``custom_title``. Returns None when the row is gone or the stored
        ``auto_title`` already matches (no-op).
        """
        ...

    def mark_unread(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        now: datetime,
    ) -> AgentSessionSummary | None:
        """Server-initiated unread flip to True after a run ends (no revision CAS).

        Only touches ACTIVE rows — never resurrects archived/deleting — and never
        bumps ``revision``. Returns None when the row is gone or archived.
        """
        ...

    def list_expired_active(
        self, scope: SessionScope, *, cutoff: datetime, limit: int
    ) -> list[AgentSessionSummary]: ...


class SessionGroupRepository(Protocol):
    """Shared session groups within one app + runtime role scope."""

    def list(self, scope: SessionScope) -> list[AgentSessionGroup]: ...

    def get(self, scope: SessionScope, group_id: str) -> AgentSessionGroup | None: ...

    def create(
        self, scope: SessionScope, name: str, *, principal: RuntimePrincipal, now: datetime
    ) -> AgentSessionGroup: ...

    def rename_cas(
        self,
        scope: SessionScope,
        group_id: str,
        expected_revision: int,
        name: str,
        *,
        principal: RuntimePrincipal,
        now: datetime,
    ) -> AgentSessionGroup | None: ...

    def delete_group_clearing_members_cas(
        self,
        scope: SessionScope,
        group_id: str,
        expected_revision: int,
        *,
        now: datetime,
    ) -> bool:
        """Atomic: CAS the group revision, clear members' group_id, delete the row."""
        ...

    def create_group_and_move_session_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        name: str,
        *,
        principal: RuntimePrincipal,
        now: datetime,
    ) -> tuple[AgentSessionGroup, AgentSessionSummary] | None:
        """Atomic (new group from session): create group + CAS-move the session."""
        ...


class NodeDeletePort(Protocol):
    """Runtime-plane transcript deletion (busy is decided by the Node)."""

    def delete(self, scope: SessionScope, session_id: str) -> Literal["deleted", "busy", "failed"]: ...

    def delete_many(self, scope: SessionScope, session_ids: list[str]) -> DeleteManyResult: ...


class RunStatusPort(Protocol):
    """Best-effort read-only run_status projection from the runtime plane."""

    def run_statuses(self, scope: SessionScope, session_ids: list[str]) -> dict[str, RunStatus]: ...


class CursorSecret(Protocol):
    """HMAC secret supplier for session-cursor signing (optional)."""

    def __call__(self) -> str | None: ...

"""SQLAlchemy adapter for the Session Catalog repository port.

Each public method owns its transaction (matching the ``session_factory``
convention used by the runtime instance service). Revision CAS updates always
bump ``revision`` and ``updated_at``, so MySQL's changed-rows rowcount is a
reliable "matched" signal (a CAS miss and a no-op write are never conflated).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import and_, case, func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_management.contracts import (
    DEFAULT_SESSION_TITLE,
    AgentSessionCounts,
    AgentSessionStatus,
    AgentSessionSummary,
    GroupFilter,
    SessionScope,
    normalize_title,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal
from libs.datetime_utils import naive_utc_now
from models.agent_session import AgentSession, SessionLifecycle, TranscriptStatus


def to_agent_session_summary(row: AgentSession) -> AgentSessionSummary:
    return AgentSessionSummary(
        id=row.id,
        title=row.effective_title,
        status=AgentSessionStatus(row.lifecycle.value),
        group_id=row.group_id,
        unread=row.unread,
        revision=row.revision,
        last_activity_at=row.last_activity_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
        auto_archived=row.auto_archived,
        transcript_status=row.transcript_status.value,
    )


def _scope_conditions(scope: SessionScope) -> list:
    return [
        AgentSession.tenant_id == scope.tenant_id,
        AgentSession.app_id == scope.app_id,
        AgentSession.runtime_role == scope.runtime_role,
    ]


class SQLAlchemyAgentSessionCatalog:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        clock: Callable[[], datetime] = naive_utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    def get(self, scope: SessionScope, session_id: str) -> AgentSessionSummary | None:
        with self._session_factory() as session:
            row = (
                session.query(AgentSession)
                .filter(*_scope_conditions(scope), AgentSession.id == session_id)
                .one_or_none()
            )
            return to_agent_session_summary(row) if row is not None else None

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
        with self._session_factory() as session:
            stmt = session.query(AgentSession).filter(
                *_scope_conditions(scope), AgentSession.lifecycle == lifecycle
            )
            if group_filter == GroupFilter.GROUP:
                stmt = stmt.filter(AgentSession.group_id == group_id)
            elif group_filter == GroupFilter.UNGROUPED:
                stmt = stmt.filter(AgentSession.group_id.is_(None))
            if unread is not None:
                stmt = stmt.filter(AgentSession.unread == unread)
            if query:
                stmt = stmt.filter(AgentSession.normalized_effective_title.like(f"%{query}%"))
            if after_activity is not None and after_id is not None:
                stmt = stmt.filter(
                    or_(
                        AgentSession.last_activity_at < after_activity,
                        and_(AgentSession.last_activity_at == after_activity, AgentSession.id < after_id),
                    )
                )
            rows = (
                stmt.order_by(AgentSession.last_activity_at.desc(), AgentSession.id.desc())
                .limit(limit + 1)
                .all()
            )
            return [to_agent_session_summary(row) for row in rows]

    def counts(self, scope: SessionScope) -> AgentSessionCounts:
        with self._session_factory() as session:
            base = session.query(func.count(AgentSession.id)).filter(*_scope_conditions(scope))
            ungrouped = (
                base.filter(
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    AgentSession.group_id.is_(None),
                ).scalar()
                or 0
            )
            archived = base.filter(AgentSession.lifecycle == SessionLifecycle.ARCHIVED).scalar() or 0
        return AgentSessionCounts(ungrouped_count=ungrouped, archived_count=archived)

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
        with self._session_factory() as session:
            existing = (
                session.query(AgentSession)
                .filter(*_scope_conditions(scope), AgentSession.id == session_id)
                .one_or_none()
            )
            if existing is not None:
                return to_agent_session_summary(existing)
            session.add(
                AgentSession(
                    id=session_id,
                    tenant_id=scope.tenant_id,
                    app_id=scope.app_id,
                    agent_id=agent_id,
                    runtime_role=scope.runtime_role,
                    lifecycle=SessionLifecycle.ACTIVE,
                    group_id=group_id,
                    unread=False,
                    auto_title=auto_title,
                    effective_title=auto_title or DEFAULT_SESSION_TITLE,
                    normalized_effective_title=normalize_title(auto_title or DEFAULT_SESSION_TITLE),
                    revision=1,
                    last_activity_at=now,
                    created_at=now,
                    updated_at=now,
                    transcript_status=TranscriptStatus.AVAILABLE,
                    created_by_type=principal.actor_type,
                    created_by_id=principal.actor_id,
                    last_actor_type=principal.actor_type,
                    last_actor_id=principal.actor_id,
                )
            )
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                winner = (
                    session.query(AgentSession)
                    .filter(*_scope_conditions(scope), AgentSession.id == session_id)
                    .one_or_none()
                )
                if winner is not None:
                    return to_agent_session_summary(winner)
                raise
            return self.get(scope, session_id)  # type: ignore[return-value]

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
        values: dict[str, object] = dict(changes)
        values["revision"] = AgentSession.revision + 1
        values["updated_at"] = now
        if principal is not None:
            values["last_actor_type"] = principal.actor_type
            values["last_actor_id"] = principal.actor_id
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.revision == expected_revision,
                )
                .values(**values)
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def transition_to_deleting_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        *,
        principal: RuntimePrincipal | None,
        started_at: datetime,
        last_error: str | None = None,
    ) -> AgentSessionSummary | None:
        values: dict[str, object] = {
            "lifecycle": SessionLifecycle.DELETING,
            "delete_started_at": started_at,
            "delete_last_error": last_error,
            "revision": AgentSession.revision + 1,
            "updated_at": started_at,
        }
        if principal is not None:
            values["last_actor_type"] = principal.actor_type
            values["last_actor_id"] = principal.actor_id
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ARCHIVED,
                    AgentSession.revision == expected_revision,
                )
                .values(**values)
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def delete_row(self, scope: SessionScope, session_id: str) -> None:
        with self._session_factory() as session:
            session.query(AgentSession).filter(
                *_scope_conditions(scope), AgentSession.id == session_id
            ).delete(synchronize_session=False)
            session.commit()

    def list_archived(self, scope: SessionScope) -> list[AgentSessionSummary]:
        with self._session_factory() as session:
            rows = (
                session.query(AgentSession)
                .filter(*_scope_conditions(scope), AgentSession.lifecycle == SessionLifecycle.ARCHIVED)
                .order_by(AgentSession.last_activity_at.desc(), AgentSession.id.desc())
                .all()
            )
            return [to_agent_session_summary(row) for row in rows]

    def delete_rows_deleting(self, scope: SessionScope, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._session_factory() as session:
            deleted = (
                session.query(AgentSession)
                .filter(
                    *_scope_conditions(scope),
                    AgentSession.id.in_(session_ids),
                    AgentSession.lifecycle == SessionLifecycle.DELETING,
                )
                .delete(synchronize_session=False)
            )
            session.commit()
        return deleted

    def restore_deleting_to_archived(self, scope: SessionScope, session_ids: list[str], *, now: datetime) -> int:
        if not session_ids:
            return 0
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id.in_(session_ids),
                    AgentSession.lifecycle == SessionLifecycle.DELETING,
                )
                .values(
                    lifecycle=SessionLifecycle.ARCHIVED,
                    delete_started_at=None,
                    delete_last_error=None,
                    revision=AgentSession.revision + 1,
                    updated_at=now,
                )
            )
            session.commit()
        return int(result.rowcount or 0)

    def archive_expired_cas(
        self,
        scope: SessionScope,
        session_id: str,
        expected_revision: int,
        *,
        cutoff: datetime,
        now: datetime,
    ) -> AgentSessionSummary | None:
        values: dict[str, object] = {
            "lifecycle": SessionLifecycle.ARCHIVED,
            "archived_at": now,
            "auto_archived": True,
            "group_id": None,
            "revision": AgentSession.revision + 1,
            "updated_at": now,
        }
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    AgentSession.revision == expected_revision,
                    AgentSession.last_activity_at < cutoff,
                )
                .values(**values)
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def bump_activity(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        event_time: datetime,
        auto_title: str | None = None,
        transcript_status: str | None = None,
    ) -> AgentSessionSummary | None:
        values: dict[str, object] = {
            # GREATEST(last_activity_at, event_time) as a portable CASE so the
            # SQLite test schema (no GREATEST) and MySQL production agree.
            "last_activity_at": case(
                (AgentSession.last_activity_at >= event_time, AgentSession.last_activity_at),
                else_=event_time,
            ),
            "updated_at": self._clock(),
        }
        if auto_title is not None:
            values["auto_title"] = auto_title
            values["effective_title"] = case(
                (AgentSession.custom_title.is_(None), auto_title),
                else_=AgentSession.effective_title,
            )
            values["normalized_effective_title"] = case(
                (AgentSession.custom_title.is_(None), normalize_title(auto_title)),
                else_=AgentSession.normalized_effective_title,
            )
        if transcript_status is not None:
            values["transcript_status"] = TranscriptStatus(transcript_status)
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                )
                .values(**values)
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def sync_auto_title(
        self,
        scope: SessionScope,
        session_id: str,
        auto_title: str,
    ) -> AgentSessionSummary | None:
        """Refresh only the auto-title (SDK summary) without touching activity.

        Used by the app-event T2 uplink (run-end title projection), which must
        not reorder the session list by bumping ``last_activity_at``.
        ``effective_title`` stays guarded by ``custom_title IS NULL`` so a user
        rename is never overwritten. The write is skipped when the stored
        ``auto_title`` already matches, so repeated delivery of the same summary
        is a no-op (T2 retries are idempotent).
        """
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    or_(
                        AgentSession.auto_title != auto_title,
                        AgentSession.auto_title.is_(None),
                    ),
                )
                .values(
                    auto_title=auto_title,
                    effective_title=case(
                        (AgentSession.custom_title.is_(None), auto_title),
                        else_=AgentSession.effective_title,
                    ),
                    normalized_effective_title=case(
                        (AgentSession.custom_title.is_(None), normalize_title(auto_title)),
                        else_=AgentSession.normalized_effective_title,
                    ),
                    updated_at=self._clock(),
                )
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def mark_unread(
        self,
        scope: SessionScope,
        session_id: str,
        *,
        now: datetime,
    ) -> AgentSessionSummary | None:
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    *_scope_conditions(scope),
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                )
                .values(unread=True, updated_at=now)
            )
            session.commit()
            if result.rowcount != 1:
                return None
            return self.get(scope, session_id)

    def list_expired_active(
        self, scope: SessionScope, *, cutoff: datetime, limit: int
    ) -> list[AgentSessionSummary]:
        with self._session_factory() as session:
            rows = (
                session.query(AgentSession)
                .filter(
                    *_scope_conditions(scope),
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    AgentSession.last_activity_at < cutoff,
                )
                .order_by(AgentSession.last_activity_at.asc(), AgentSession.id.asc())
                .limit(limit)
                .all()
            )
            return [to_agent_session_summary(row) for row in rows]

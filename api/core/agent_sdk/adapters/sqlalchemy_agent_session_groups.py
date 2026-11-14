"""SQLAlchemy adapter for the Session Group repository port.

Group CRUD and the two inherently multi-row, single-transaction operations
(delete group -> members fall into Ungrouped; new group from session -> create
group + move session) are owned by this adapter so their atomicity is
guaranteed by a single commit.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.agent_sdk.adapters.sqlalchemy_agent_session_catalog import to_agent_session_summary
from core.agent_sdk.application.session_management.contracts import (
    AgentSessionGroup,
    AgentSessionSummary,
    SessionScope,
    normalize_title,
)
from core.agent_sdk.application.session_management.errors import SessionGroupNameConflict
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal
from libs.datetime_utils import naive_utc_now
from models.agent_session import AgentSession, SessionLifecycle
from models.agent_session import AgentSessionGroup as AgentSessionGroupModel


def _group_scope_conditions(scope: SessionScope) -> list:
    return [
        AgentSessionGroupModel.tenant_id == scope.tenant_id,
        AgentSessionGroupModel.app_id == scope.app_id,
        AgentSessionGroupModel.runtime_role == scope.runtime_role,
    ]


def _to_group_dto(group: AgentSessionGroupModel, session_count: int) -> AgentSessionGroup:
    return AgentSessionGroup(
        id=group.id,
        name=group.name,
        revision=group.revision,
        session_count=session_count,
        created_at=group.created_at,
        updated_at=group.updated_at,
    )


def _active_session_count(session: Session, scope: SessionScope, group_id: str) -> int:
    return (
        session.query(func.count(AgentSession.id))
        .filter(
            AgentSession.tenant_id == scope.tenant_id,
            AgentSession.app_id == scope.app_id,
            AgentSession.runtime_role == scope.runtime_role,
            AgentSession.lifecycle == SessionLifecycle.ACTIVE,
            AgentSession.group_id == group_id,
        )
        .scalar()
        or 0
    )


class SQLAlchemyAgentSessionGroups:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        clock: Callable[[], datetime] = naive_utc_now,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    def list(self, scope: SessionScope) -> list[AgentSessionGroup]:
        with self._session_factory() as session:
            groups = (
                session.query(AgentSessionGroupModel)
                .filter(*_group_scope_conditions(scope))
                .order_by(AgentSessionGroupModel.created_at.asc(), AgentSessionGroupModel.id.asc())
                .all()
            )
            counts = dict(
                session.query(AgentSession.group_id, func.count(AgentSession.id))
                .filter(
                    AgentSession.tenant_id == scope.tenant_id,
                    AgentSession.app_id == scope.app_id,
                    AgentSession.runtime_role == scope.runtime_role,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    AgentSession.group_id.isnot(None),
                )
                .group_by(AgentSession.group_id)
                .all()
            )
            return [_to_group_dto(group, counts.get(group.id, 0)) for group in groups]

    def get(self, scope: SessionScope, group_id: str) -> AgentSessionGroup | None:
        # Lightweight lookup used on hot validation paths; session_count is not
        # populated here (display counts only come from ``list`` / ``create`` /
        # ``rename_cas`` / ``new group from session``).
        with self._session_factory() as session:
            group = (
                session.query(AgentSessionGroupModel)
                .filter(*_group_scope_conditions(scope), AgentSessionGroupModel.id == group_id)
                .one_or_none()
            )
            return _to_group_dto(group, 0) if group is not None else None

    def create(
        self, scope: SessionScope, name: str, *, principal: RuntimePrincipal, now: datetime
    ) -> AgentSessionGroup:
        with self._session_factory() as session:
            group = AgentSessionGroupModel(
                tenant_id=scope.tenant_id,
                app_id=scope.app_id,
                runtime_role=scope.runtime_role,
                name=name,
                normalized_name=normalize_title(name),
                revision=1,
                created_by_type=principal.actor_type,
                created_by_id=principal.actor_id,
                last_actor_type=principal.actor_type,
                last_actor_id=principal.actor_id,
            )
            session.add(group)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise SessionGroupNameConflict() from None
            return _to_group_dto(group, 0)

    def rename_cas(
        self,
        scope: SessionScope,
        group_id: str,
        expected_revision: int,
        name: str,
        *,
        principal: RuntimePrincipal,
        now: datetime,
    ) -> AgentSessionGroup | None:
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSessionGroupModel)
                .where(
                    *_group_scope_conditions(scope),
                    AgentSessionGroupModel.id == group_id,
                    AgentSessionGroupModel.revision == expected_revision,
                )
                .values(
                    name=name,
                    normalized_name=normalize_title(name),
                    revision=AgentSessionGroupModel.revision + 1,
                    updated_at=now,
                    last_actor_type=principal.actor_type,
                    last_actor_id=principal.actor_id,
                )
            )
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise SessionGroupNameConflict() from None
            if result.rowcount != 1:
                return None
            group = (
                session.query(AgentSessionGroupModel)
                .filter(*_group_scope_conditions(scope), AgentSessionGroupModel.id == group_id)
                .one()
            )
            return _to_group_dto(group, _active_session_count(session, scope, group_id))

    def delete_group_clearing_members_cas(
        self,
        scope: SessionScope,
        group_id: str,
        expected_revision: int,
        *,
        now: datetime,
    ) -> bool:
        with self._session_factory() as session:
            # Clear members first; the whole transaction rolls back if the group
            # CAS delete below does not match (concurrent rename/delete).
            session.execute(
                update(AgentSession)
                .where(
                    AgentSession.tenant_id == scope.tenant_id,
                    AgentSession.app_id == scope.app_id,
                    AgentSession.runtime_role == scope.runtime_role,
                    AgentSession.group_id == group_id,
                )
                .values(
                    group_id=None,
                    revision=AgentSession.revision + 1,
                    updated_at=now,
                )
            )
            deleted = (
                session.query(AgentSessionGroupModel)
                .filter(
                    *_group_scope_conditions(scope),
                    AgentSessionGroupModel.id == group_id,
                    AgentSessionGroupModel.revision == expected_revision,
                )
                .delete(synchronize_session=False)
            )
            if deleted != 1:
                session.rollback()
                return False
            session.commit()
            return True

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
        with self._session_factory() as session:
            group = AgentSessionGroupModel(
                tenant_id=scope.tenant_id,
                app_id=scope.app_id,
                runtime_role=scope.runtime_role,
                name=name,
                normalized_name=normalize_title(name),
                revision=1,
                created_by_type=principal.actor_type,
                created_by_id=principal.actor_id,
                last_actor_type=principal.actor_type,
                last_actor_id=principal.actor_id,
            )
            session.add(group)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                raise SessionGroupNameConflict() from None

            result = session.execute(
                update(AgentSession)
                .where(
                    AgentSession.tenant_id == scope.tenant_id,
                    AgentSession.app_id == scope.app_id,
                    AgentSession.runtime_role == scope.runtime_role,
                    AgentSession.id == session_id,
                    AgentSession.lifecycle == SessionLifecycle.ACTIVE,
                    AgentSession.revision == expected_revision,
                )
                .values(
                    group_id=group.id,
                    revision=AgentSession.revision + 1,
                    updated_at=now,
                    last_actor_type=principal.actor_type,
                    last_actor_id=principal.actor_id,
                )
            )
            if result.rowcount != 1:
                session.rollback()
                return None
            session.commit()

            session_row = (
                session.query(AgentSession)
                .filter(
                    AgentSession.tenant_id == scope.tenant_id,
                    AgentSession.app_id == scope.app_id,
                    AgentSession.runtime_role == scope.runtime_role,
                    AgentSession.id == session_id,
                )
                .one()
            )
            return _to_group_dto(group, 1), to_agent_session_summary(session_row)

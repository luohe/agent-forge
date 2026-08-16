from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Protocol, cast

from sqlalchemy import Select, and_, or_, select, text, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.application.contracts import SessionLease, TrustedSessionContext
from core.agent_sdk.application.ports import AgentSessionRepository
from libs.datetime_utils import naive_utc_now
from models.agent_session import AgentSession, OwnerType, SessionStatus


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return naive_utc_now()


class SQLAlchemyAgentSessionRepository(AgentSessionRepository):
    """Portable SQLAlchemy adapter with generation-fenced session writes."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        clock: Clock | None = None,
        owner_timeout: timedelta = timedelta(seconds=30),
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock or SystemClock()
        self._owner_timeout = owner_timeout

    async def claim_session(self, session_id: str, worker_id: str) -> SessionLease | None:
        return await asyncio.to_thread(self._claim_session, session_id, worker_id)

    def _claim_session(self, session_id: str, worker_id: str) -> SessionLease | None:
        now = self._clock.now()
        stale_before = now - self._owner_timeout
        with self._session_factory() as session:
            current_generation = session.scalar(
                select(AgentSession.owner_generation).where(
                    AgentSession.id == session_id,
                    AgentSession.deleted_at.is_(None),
                )
            )
            if current_generation is None:
                return None
            claimed_generation = current_generation + 1
            result = session.execute(
                update(AgentSession)
                .where(
                    AgentSession.id == session_id,
                    AgentSession.owner_generation == current_generation,
                    AgentSession.deleted_at.is_(None),
                    AgentSession.status.not_in((SessionStatus.CLOSED, SessionStatus.UNAVAILABLE)),
                    or_(
                        AgentSession.status == SessionStatus.IDLE.value,
                        AgentSession.runtime_owner.is_(None),
                        AgentSession.owner_heartbeat_at.is_(None),
                        AgentSession.owner_heartbeat_at < stale_before,
                    ),
                )
                .values(
                    runtime_owner=worker_id,
                    owner_generation=AgentSession.owner_generation + 1,
                    owner_heartbeat_at=now,
                    status=SessionStatus.ACTIVE,
                    last_active_at=now,
                )
            )
            if cast(CursorResult, result).rowcount != 1:
                session.rollback()
                return None
            session.commit()
            lease_row = session.execute(
                select(
                    AgentSession.id,
                    AgentSession.runtime_owner,
                    AgentSession.owner_generation,
                    AgentSession.input_cursor,
                ).where(
                    AgentSession.id == session_id,
                    AgentSession.runtime_owner == worker_id,
                    AgentSession.owner_generation == claimed_generation,
                    AgentSession.deleted_at.is_(None),
                )
            ).one_or_none()
        if lease_row is None:
            return None
        return SessionLease(
            session_id=lease_row.id,
            worker_id=lease_row.runtime_owner,
            owner_generation=lease_row.owner_generation,
            input_cursor=lease_row.input_cursor,
        )

    async def renew_owner(self, session_id: str, generation: int, now: datetime) -> bool:
        return await asyncio.to_thread(self._renew_owner, session_id, generation, now)

    def _renew_owner(self, session_id: str, generation: int, now: datetime) -> bool:
        return self._execute_fenced_update(
            session_id,
            generation,
            owner_heartbeat_at=now,
            last_active_at=now,
        )

    async def release_owner(self, session_id: str, generation: int) -> bool:
        return await asyncio.to_thread(self._release_owner, session_id, generation)

    def _release_owner(self, session_id: str, generation: int) -> bool:
        return self._execute_fenced_update(
            session_id,
            generation,
            runtime_owner=None,
            owner_heartbeat_at=None,
            status=SessionStatus.IDLE,
            last_active_at=self._clock.now(),
        )

    async def advance_input_cursor(self, session_id: str, generation: int, cursor: str, sequence: int) -> bool:
        return await asyncio.to_thread(self._advance_input_cursor, session_id, generation, cursor, sequence)

    def _advance_input_cursor(self, session_id: str, generation: int, cursor: str, sequence: int) -> bool:
        return self._execute_fenced_update(
            session_id,
            generation,
            input_cursor=cursor,
            last_input_sequence=sequence,
            last_active_at=self._clock.now(),
        )

    async def reserve_output_sequence(self, session_id: str, generation: int) -> int | None:
        return await asyncio.to_thread(self._reserve_output_sequence, session_id, generation)

    def _reserve_output_sequence(self, session_id: str, generation: int) -> int | None:
        for _ in range(10):
            with self._session_factory() as session:
                current = session.scalar(
                    self._fenced_select(session_id, generation).with_only_columns(AgentSession.last_output_sequence)
                )
                if current is None:
                    return None
                reserved = current + 1
                result = session.execute(
                    update(AgentSession)
                    .where(
                        AgentSession.id == session_id,
                        AgentSession.owner_generation == generation,
                        AgentSession.runtime_owner.is_not(None),
                        AgentSession.deleted_at.is_(None),
                        AgentSession.last_output_sequence == current,
                    )
                    .values(last_output_sequence=reserved, last_active_at=self._clock.now())
                )
                if cast(CursorResult, result).rowcount == 1:
                    session.commit()
                    return reserved
                session.rollback()
        return None

    async def load_session_context(self, session_id: str, generation: int) -> TrustedSessionContext:
        return await asyncio.to_thread(self._load_session_context, session_id, generation)

    def _load_session_context(self, session_id: str, generation: int) -> TrustedSessionContext:
        with self._session_factory() as session:
            row = (
                session.execute(
                    text(
                        """
                    SELECT s.id, s.sdk_session_id, s.tenant_id, s.owner_type, s.owner_id,
                           s.agent_id, s.app_id, s.storage_prefix
                    FROM agent_sessions AS s
                    JOIN tenants AS t ON t.id = s.tenant_id
                    JOIN agents AS a
                      ON a.id = s.agent_id
                     AND a.tenant_id = s.tenant_id
                     AND (a.app_id = s.app_id OR a.backing_app_id = s.app_id)
                    JOIN apps AS app ON app.id = s.app_id AND app.tenant_id = s.tenant_id
                    WHERE s.id = :session_id
                      AND s.owner_generation = :generation
                      AND s.runtime_owner IS NOT NULL
                      AND s.deleted_at IS NULL
                      AND (
                        (s.owner_type = :account_type AND EXISTS (
                          SELECT 1
                          FROM accounts AS account
                          JOIN tenant_account_joins AS membership
                            ON membership.account_id = account.id
                           AND membership.tenant_id = s.tenant_id
                          WHERE account.id = s.owner_id
                        ))
                        OR
                        (s.owner_type = :end_user_type AND EXISTS (
                          SELECT 1
                          FROM end_users AS end_user
                          WHERE end_user.id = s.owner_id
                            AND end_user.tenant_id = s.tenant_id
                            AND end_user.app_id = s.app_id
                        ))
                      )
                    """
                    ),
                    {
                        "session_id": session_id,
                        "generation": generation,
                        "account_type": OwnerType.ACCOUNT.value,
                        "end_user_type": OwnerType.END_USER.value,
                    },
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise LookupError("agent session context is missing, stale, or outside its trusted owner chain")
        return TrustedSessionContext(
            session_id=row["id"],
            sdk_session_id=row["sdk_session_id"],
            tenant_id=row["tenant_id"],
            owner_type=row["owner_type"],
            owner_id=row["owner_id"],
            agent_id=row["agent_id"],
            app_id=row["app_id"],
            storage_prefix=row["storage_prefix"],
        )

    def _execute_fenced_update(self, session_id: str, generation: int, **values: object) -> bool:
        with self._session_factory() as session:
            result = session.execute(
                update(AgentSession)
                .where(
                    AgentSession.id == session_id,
                    AgentSession.owner_generation == generation,
                    AgentSession.runtime_owner.is_not(None),
                    AgentSession.deleted_at.is_(None),
                )
                .values(**values)
            )
            if cast(CursorResult, result).rowcount != 1:
                session.rollback()
                return False
            session.commit()
            return True

    @staticmethod
    def _fenced_select(session_id: str, generation: int) -> Select[tuple[AgentSession]]:
        return select(AgentSession).where(
            and_(
                AgentSession.id == session_id,
                AgentSession.owner_generation == generation,
                AgentSession.runtime_owner.is_not(None),
                AgentSession.deleted_at.is_(None),
            )
        )

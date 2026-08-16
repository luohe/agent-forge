from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.adapters.sqlalchemy_agent_session_repository import SQLAlchemyAgentSessionRepository
from models.agent_session import AgentSession, OwnerType, SessionStatus

pytestmark = pytest.mark.anyio

NOW = datetime(2026, 8, 17, 12, 0, 0)


class FixedClock:
    def now(self) -> datetime:
        return NOW


@pytest.fixture
def session_factory(tmp_path: Path) -> Iterator[sessionmaker[Session]]:
    engine = create_engine(f"sqlite:///{tmp_path / 'sessions.db'}")
    AgentSession.__table__.create(engine)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE tenants (id VARCHAR(36) PRIMARY KEY)"))
        connection.execute(text("INSERT INTO tenants (id) VALUES ('tenant-1')"))
        connection.execute(text("CREATE TABLE accounts (id VARCHAR(36) PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE tenant_account_joins (tenant_id VARCHAR(36), account_id VARCHAR(36))"))
        connection.execute(
            text("CREATE TABLE end_users (id VARCHAR(36) PRIMARY KEY, tenant_id VARCHAR(36), app_id VARCHAR(36))")
        )
        connection.execute(
            text(
                "CREATE TABLE agents (id VARCHAR(36) PRIMARY KEY, tenant_id VARCHAR(36), "
                "app_id VARCHAR(36), backing_app_id VARCHAR(36))"
            )
        )
        connection.execute(text("CREATE TABLE apps (id VARCHAR(36) PRIMARY KEY, tenant_id VARCHAR(36))"))
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def session_id(session_factory: sessionmaker[Session]) -> str:
    with session_factory() as session:
        agent_session = AgentSession(
            id="session-1",
            tenant_id="tenant-1",
            owner_type=OwnerType.ACCOUNT,
            owner_id="owner-1",
            agent_id="agent-1",
            app_id="app-1",
            storage_prefix="sessions/session-1",
            status=SessionStatus.IDLE,
        )
        session.add(agent_session)
        session.commit()
    return agent_session.id


@pytest.fixture
def repository(session_factory: sessionmaker[Session]) -> SQLAlchemyAgentSessionRepository:
    return SQLAlchemyAgentSessionRepository(session_factory, clock=FixedClock(), owner_timeout=timedelta(seconds=30))


async def test_stale_generation_cannot_advance_cursor(repository, session_factory, session_id):
    first = await repository.claim_session(session_id, "worker-a")
    assert first is not None
    await repository.release_owner(session_id, first.owner_generation)
    second = await repository.claim_session(session_id, "worker-b")
    assert second is not None

    updated = await repository.advance_input_cursor(session_id, first.owner_generation, "1700000000000-0", 1)

    assert updated is False
    with session_factory() as session:
        stored = session.get(AgentSession, session_id)
        assert stored is not None
        assert stored.input_cursor != "1700000000000-0"


async def test_concurrent_claim_has_single_winner(repository, session_id):
    claims = await asyncio.gather(
        repository.claim_session(session_id, "worker-a"),
        repository.claim_session(session_id, "worker-b"),
    )

    leases = [claim for claim in claims if claim is not None]
    assert len(leases) == 1
    assert leases[0].owner_generation == 1


async def test_stale_owner_cannot_renew_release_or_reserve_output(repository, session_id):
    first = await repository.claim_session(session_id, "worker-a")
    assert first is not None
    assert await repository.release_owner(session_id, first.owner_generation) is True
    second = await repository.claim_session(session_id, "worker-b")
    assert second is not None

    assert await repository.renew_owner(session_id, first.owner_generation, NOW) is False
    assert await repository.release_owner(session_id, first.owner_generation) is False
    assert await repository.reserve_output_sequence(session_id, first.owner_generation) is None
    assert await repository.reserve_output_sequence(session_id, second.owner_generation) == 1
    assert await repository.reserve_output_sequence(session_id, second.owner_generation) == 2


async def test_claim_replaces_fresh_owner_when_session_is_idle(repository, session_factory, session_id):
    with session_factory() as session:
        stored = session.get(AgentSession, session_id)
        assert stored is not None
        stored.status = SessionStatus.IDLE
        stored.runtime_owner = "worker-a"
        stored.owner_generation = 7
        stored.owner_heartbeat_at = NOW
        session.commit()

    lease = await repository.claim_session(session_id, "worker-b")

    assert lease is not None
    assert lease.worker_id == "worker-b"
    assert lease.owner_generation == 8
    with session_factory() as session:
        stored = session.get(AgentSession, session_id)
        assert stored is not None
        assert stored.runtime_owner == "worker-b"
        assert stored.owner_generation == 8


async def test_claim_reclaims_stale_owner_and_atomically_increments_generation(repository, session_factory, session_id):
    with session_factory() as session:
        stored = session.get(AgentSession, session_id)
        assert stored is not None
        stored.runtime_owner = "dead-worker"
        stored.owner_generation = 7
        stored.owner_heartbeat_at = NOW - timedelta(seconds=31)
        session.commit()

    lease = await repository.claim_session(session_id, "worker-b")

    assert lease is not None
    assert lease.worker_id == "worker-b"
    assert lease.owner_generation == 8


async def test_current_generation_can_advance_cursor(repository, session_factory, session_id):
    lease = await repository.claim_session(session_id, "worker-a")
    assert lease is not None

    assert await repository.advance_input_cursor(session_id, lease.owner_generation, "1700000000000-0", 9) is True
    with session_factory() as session:
        cursor, sequence = session.execute(
            select(AgentSession.input_cursor, AgentSession.last_input_sequence).where(AgentSession.id == session_id)
        ).one()
    assert (cursor, sequence) == ("1700000000000-0", 9)


async def test_load_context_rebuilds_complete_account_permission_chain(repository, session_factory, session_id):
    with session_factory() as session:
        session.execute(text("INSERT INTO accounts (id) VALUES ('owner-1')"))
        session.execute(text("INSERT INTO tenant_account_joins (tenant_id, account_id) VALUES ('tenant-1', 'owner-1')"))
        session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, app_id, backing_app_id) "
                "VALUES ('agent-1', 'tenant-1', 'app-1', NULL)"
            )
        )
        session.execute(text("INSERT INTO apps (id, tenant_id) VALUES ('app-1', 'tenant-1')"))
        session.commit()
    lease = await repository.claim_session(session_id, "worker-a")
    assert lease is not None

    context = await repository.load_session_context(session_id, lease.owner_generation)

    assert context.session_id == session_id
    assert context.tenant_id == "tenant-1"
    assert context.owner_type == "account"
    assert context.owner_id == "owner-1"
    assert context.agent_id == "agent-1"
    assert context.app_id == "app-1"


async def test_load_context_rejects_broken_tenant_owner_agent_or_app_chain(repository, session_factory, session_id):
    with session_factory() as session:
        session.execute(text("INSERT INTO accounts (id) VALUES ('owner-1')"))
        session.execute(text("INSERT INTO tenant_account_joins (tenant_id, account_id) VALUES ('tenant-2', 'owner-1')"))
        session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, app_id, backing_app_id) "
                "VALUES ('agent-1', 'tenant-2', 'app-1', NULL)"
            )
        )
        session.execute(text("INSERT INTO apps (id, tenant_id) VALUES ('app-1', 'tenant-2')"))
        session.commit()
    lease = await repository.claim_session(session_id, "worker-a")
    assert lease is not None

    with pytest.raises(LookupError):
        await repository.load_session_context(session_id, lease.owner_generation)


async def test_load_context_accepts_end_user_only_for_same_tenant_and_app(repository, session_factory, session_id):
    with session_factory() as session:
        stored = session.get(AgentSession, session_id)
        assert stored is not None
        stored.owner_type = OwnerType.END_USER
        session.execute(text("INSERT INTO end_users (id, tenant_id, app_id) VALUES ('owner-1', 'tenant-1', 'app-1')"))
        session.execute(
            text(
                "INSERT INTO agents (id, tenant_id, app_id, backing_app_id) "
                "VALUES ('agent-1', 'tenant-1', 'app-1', NULL)"
            )
        )
        session.execute(text("INSERT INTO apps (id, tenant_id) VALUES ('app-1', 'tenant-1')"))
        session.commit()
    lease = await repository.claim_session(session_id, "worker-a")
    assert lease is not None

    context = await repository.load_session_context(session_id, lease.owner_generation)

    assert context.owner_type == "end_user"

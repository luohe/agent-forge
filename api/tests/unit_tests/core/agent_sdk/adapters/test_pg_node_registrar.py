"""Tests for PgNodeRegistrar (Task 8/9 wiring): node identity upsert to PG.

Uses in-memory SQLite so the register/deregister writes are asserted against real
ORM semantics. register() is async (asyncio.to_thread wraps the sync write), so
each case drives it through asyncio.run.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.agent_sdk.adapters.pg_node_registrar import PgNodeRegistrar
from models.agent_app_instance import Node, NodeStatus


def _session_factory():
    # register() offloads the write via asyncio.to_thread, so the sync write runs
    # on a different thread; StaticPool + check_same_thread=False shares one
    # in-memory connection across threads (production PG is shared naturally).
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Node.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


def _get_node(session_factory, node_id) -> Node | None:
    with session_factory() as session:
        return session.get(Node, node_id)


def test_register_inserts_online_node() -> None:
    sf = _session_factory()
    registrar = PgNodeRegistrar(session_factory=sf)
    asyncio.run(registrar.register("node-a", "http://10.0.0.1:8100"))

    node = _get_node(sf, "node-a")
    assert node is not None
    assert node.status == NodeStatus.ONLINE
    assert node.internal_url == "http://10.0.0.1:8100"


def test_register_is_idempotent_and_refreshes_url() -> None:
    # A Node Agent restart re-registers; it must update, not duplicate or fail.
    sf = _session_factory()
    registrar = PgNodeRegistrar(session_factory=sf)
    asyncio.run(registrar.register("node-a", "http://10.0.0.1:8100"))
    asyncio.run(registrar.register("node-a", "http://10.0.0.9:8100"))

    with sf() as session:
        rows = session.query(Node).filter_by(node_id="node-a").all()
    assert len(rows) == 1
    assert rows[0].internal_url == "http://10.0.0.9:8100"
    assert rows[0].status == NodeStatus.ONLINE


def test_deregister_marks_offline() -> None:
    sf = _session_factory()
    registrar = PgNodeRegistrar(session_factory=sf)
    asyncio.run(registrar.register("node-a", "http://10.0.0.1:8100"))
    asyncio.run(registrar.deregister("node-a"))

    node = _get_node(sf, "node-a")
    assert node is not None
    assert node.status == NodeStatus.OFFLINE


def test_deregister_missing_node_is_noop() -> None:
    sf = _session_factory()
    registrar = PgNodeRegistrar(session_factory=sf)
    asyncio.run(registrar.deregister("ghost"))  # must not raise
    assert _get_node(sf, "ghost") is None

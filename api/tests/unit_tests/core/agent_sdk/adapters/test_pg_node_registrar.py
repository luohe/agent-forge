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
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus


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
    AgentAppInstance.__table__.create(engine)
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


def _add_instance(sf, *, app_id, node_id, status) -> None:
    with sf() as session:
        session.add(
            AgentAppInstance(
                app_id=app_id,
                tenant_id="tenant-a",
                node_id=node_id,
                status=status,
                generation=0,
                local_data_path=f"/data/{app_id}",
            )
        )
        session.commit()


def test_register_invalidates_stale_instances_on_this_node() -> None:
    # On node restart the startup sweep removed every container, but the DB rows
    # still say serviceable. register() must mark this node's provisioned rows
    # UNAVAILABLE so the Preview send path rebuilds them on per-agent env rather
    # than bare-ensuring on the node-level fallback.
    sf = _session_factory()
    _add_instance(sf, app_id="app-ready", node_id="node-a", status=AppInstanceStatus.READY)
    _add_instance(sf, app_id="app-running", node_id="node-a", status=AppInstanceStatus.RUNNING)
    _add_instance(sf, app_id="app-init", node_id="node-a", status=AppInstanceStatus.INITIALIZING)
    _add_instance(sf, app_id="app-other-node", node_id="node-b", status=AppInstanceStatus.READY)

    registrar = PgNodeRegistrar(session_factory=sf)
    asyncio.run(registrar.register("node-a", "http://10.0.0.1:8100"))

    with sf() as session:
        by_app = {i.app_id: i.status for i in session.query(AgentAppInstance).all()}
    # This node's live-container rows are invalidated ...
    assert by_app["app-ready"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-running"] == AppInstanceStatus.UNAVAILABLE
    # ... an in-flight provision is left alone (not a live container) ...
    assert by_app["app-init"] == AppInstanceStatus.INITIALIZING
    # ... and another node's instance is untouched.
    assert by_app["app-other-node"] == AppInstanceStatus.READY

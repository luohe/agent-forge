"""Tests for the console-owned node registration service (ADR-1).

Mirrors the retired node-side PgNodeRegistrar semantics against in-memory
SQLite: upsert + stale-instance sweep, now as one synchronous transaction on
the console.
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from services.agent_node_registration_service import deregister_node, register_node


def _session_factory():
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


def test_register_inserts_online_node() -> None:
    sf = _session_factory()
    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100")
        session.commit()

    node = _get_node(sf, "node-a")
    assert node is not None
    assert node.status == NodeStatus.ONLINE
    assert node.internal_url == "http://10.0.0.1:8100"


def test_register_is_idempotent_and_refreshes_url() -> None:
    sf = _session_factory()
    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100")
        session.commit()
    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.9:8100")
        session.commit()

    with sf() as session:
        rows = session.query(Node).filter_by(node_id="node-a").all()
    assert len(rows) == 1
    assert rows[0].internal_url == "http://10.0.0.9:8100"
    assert rows[0].status == NodeStatus.ONLINE


def test_deregister_marks_offline() -> None:
    sf = _session_factory()
    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100")
        session.commit()
    with sf() as session:
        deregister_node(session, node_id="node-a")

    node = _get_node(sf, "node-a")
    assert node is not None
    assert node.status == NodeStatus.OFFLINE


def test_deregister_missing_node_is_noop() -> None:
    sf = _session_factory()
    with sf() as session:
        deregister_node(session, node_id="ghost")  # must not raise
    assert _get_node(sf, "ghost") is None


def test_register_invalidates_stale_instances_on_this_node() -> None:
    # Node restart: the startup sweep removed every container, but the DB rows
    # still say serviceable. Registration must mark this node's provisioned rows
    # UNAVAILABLE so the Preview send path rebuilds them.
    sf = _session_factory()
    _add_instance(sf, app_id="app-ready", node_id="node-a", status=AppInstanceStatus.READY)
    _add_instance(sf, app_id="app-running", node_id="node-a", status=AppInstanceStatus.RUNNING)
    _add_instance(sf, app_id="app-stopped", node_id="node-a", status=AppInstanceStatus.STOPPED)
    _add_instance(sf, app_id="app-init", node_id="node-a", status=AppInstanceStatus.INITIALIZING)
    _add_instance(sf, app_id="app-other-node", node_id="node-b", status=AppInstanceStatus.READY)

    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100")
        session.commit()

    with sf() as session:
        by_app = {i.app_id: i.status for i in session.query(AgentAppInstance).all()}
    assert by_app["app-ready"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-running"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-stopped"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-init"] == AppInstanceStatus.INITIALIZING
    assert by_app["app-other-node"] == AppInstanceStatus.READY

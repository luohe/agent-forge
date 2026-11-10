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


class _StubIndex:
    """In-memory stand-in for the Redis reverse index (ADR-3)."""

    def __init__(self, members: dict[str, set[str]] | None = None, *, broken: bool = False) -> None:
        self._members = members or {}
        self._broken = broken
        self.discarded: list[tuple[str, list[str]]] = []

    def members(self, node_id: str) -> set[str]:
        if self._broken:
            raise ConnectionError("redis down")
        return set(self._members.get(node_id, set()))

    def discard_many(self, node_id: str, instance_ids: list[str]) -> None:
        self.discarded.append((node_id, list(instance_ids)))
        self._members.setdefault(node_id, set()).difference_update(instance_ids)


def _live_instance_ids(sf) -> dict[str, str]:
    with sf() as session:
        return {i.app_id: i.id for i in session.query(AgentAppInstance).all()}


def test_register_sweeps_only_indexed_members_and_discards_them() -> None:
    sf = _session_factory()
    _add_instance(sf, app_id="app-indexed", node_id="node-a", status=AppInstanceStatus.RUNNING)
    _add_instance(sf, app_id="app-unindexed", node_id="node-a", status=AppInstanceStatus.RUNNING)
    ids = _live_instance_ids(sf)
    index = _StubIndex({"node-a": {ids["app-indexed"]}})

    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        by_app = {i.app_id: i.status for i in session.query(AgentAppInstance).all()}
    assert by_app["app-indexed"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-unindexed"] == AppInstanceStatus.RUNNING
    assert index.discarded == [("node-a", [ids["app-indexed"]])]
    assert index.members("node-a") == set()


def test_register_ignores_index_members_owned_by_other_nodes() -> None:
    # A stale/bogus index entry must never poison another node's instance row.
    sf = _session_factory()
    _add_instance(sf, app_id="app-other-node", node_id="node-b", status=AppInstanceStatus.RUNNING)
    ids = _live_instance_ids(sf)
    index = _StubIndex({"node-a": {ids["app-other-node"]}})

    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.RUNNING
    assert index.discarded == []


def test_register_empty_index_sweeps_nothing() -> None:
    sf = _session_factory()
    _add_instance(sf, app_id="app-running", node_id="node-a", status=AppInstanceStatus.RUNNING)
    index = _StubIndex()  # healthy but empty: node has no live instances

    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.RUNNING


def test_register_index_read_failure_falls_back_to_db_scan() -> None:
    sf = _session_factory()
    _add_instance(sf, app_id="app-running", node_id="node-a", status=AppInstanceStatus.RUNNING)
    index = _StubIndex(broken=True)

    with sf() as session:
        register_node(session, node_id="node-a", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.UNAVAILABLE

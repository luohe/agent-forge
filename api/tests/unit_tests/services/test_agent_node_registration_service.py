"""Tests for the console-owned node registration service (agent-node-logical-binding §2).

Registration is reversed: physical nodes only refresh their bound logical
row (internal_url/last_seen) and sweep that logical node's stale live
instances; unbound registration creates nothing. Mirrored against in-memory
SQLite.
"""

from __future__ import annotations

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from services.agent_node_registration_service import register_physical_node, resolve_node_binding


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Node.__table__.create(engine)
    AgentAppInstance.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


def _add_node(sf, *, node_id: str, physical_node_id: str | None) -> None:
    """Insert a logical node row; physical_node_id=None = admin-created, unbound."""
    with sf() as session:
        session.add(
            Node(
                node_id=node_id,
                status=NodeStatus.ONLINE,
                allowed_tenants="",
                physical_node_id=physical_node_id,
            )
        )
        session.commit()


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


def test_resolve_node_binding_hit() -> None:
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    with sf() as session:
        node = resolve_node_binding(session, physical_node_id="phys-1")
    assert node is not None
    assert node.node_id == "logical-a"


def test_resolve_node_binding_miss() -> None:
    sf = _session_factory()
    _add_node(sf, node_id="logical-unbound", physical_node_id=None)
    with sf() as session:
        assert resolve_node_binding(session, physical_node_id="phys-ghost") is None


def test_register_unbound_creates_no_row_and_writes_nothing() -> None:
    sf = _session_factory()
    with sf() as session:
        bound, node = register_physical_node(
            session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100"
        )
        session.commit()
    assert bound is False
    assert node is None
    with sf() as session:
        assert session.scalar(select(func.count()).select_from(Node)) == 0


def test_register_bound_refreshes_url_and_last_seen_and_returns_node() -> None:
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    with sf() as session:
        bound, node = register_physical_node(
            session, physical_node_id="phys-1", internal_url="http://10.0.0.9:8100"
        )
        session.commit()
        assert bound is True
        assert node is not None
        assert node.node_id == "logical-a"

    with sf() as session:
        row = session.get(Node, "logical-a")
        assert row is not None
        assert row.internal_url == "http://10.0.0.9:8100"
        assert row.last_seen is not None


def test_register_bound_sweeps_stale_instances_of_that_logical_node() -> None:
    # Bound physical restart: the startup sweep removed every container, but DB
    # rows on the logical node still say serviceable — they must flip UNAVAILABLE.
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    _add_node(sf, node_id="logical-b", physical_node_id="phys-2")
    _add_instance(sf, app_id="app-ready", node_id="logical-a", status=AppInstanceStatus.READY)
    _add_instance(sf, app_id="app-running", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    _add_instance(sf, app_id="app-stopped", node_id="logical-a", status=AppInstanceStatus.STOPPED)
    _add_instance(sf, app_id="app-init", node_id="logical-a", status=AppInstanceStatus.INITIALIZING)
    _add_instance(sf, app_id="app-other-node", node_id="logical-b", status=AppInstanceStatus.READY)

    with sf() as session:
        bound, _ = register_physical_node(
            session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100"
        )
        session.commit()
    assert bound is True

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
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    _add_instance(sf, app_id="app-indexed", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    _add_instance(sf, app_id="app-unindexed", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    ids = _live_instance_ids(sf)
    index = _StubIndex({"logical-a": {ids["app-indexed"]}})

    with sf() as session:
        register_physical_node(session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        by_app = {i.app_id: i.status for i in session.query(AgentAppInstance).all()}
    assert by_app["app-indexed"] == AppInstanceStatus.UNAVAILABLE
    assert by_app["app-unindexed"] == AppInstanceStatus.RUNNING
    assert index.discarded == [("logical-a", [ids["app-indexed"]])]
    assert index.members("logical-a") == set()


def test_register_ignores_index_members_owned_by_other_nodes() -> None:
    # A stale/bogus index entry must never poison another node's instance row.
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    _add_instance(sf, app_id="app-other-node", node_id="logical-b", status=AppInstanceStatus.RUNNING)
    ids = _live_instance_ids(sf)
    index = _StubIndex({"logical-a": {ids["app-other-node"]}})

    with sf() as session:
        register_physical_node(session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.RUNNING
    assert index.discarded == []


def test_register_empty_index_sweeps_nothing() -> None:
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    _add_instance(sf, app_id="app-running", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    index = _StubIndex()  # healthy but empty: node has no live instances

    with sf() as session:
        register_physical_node(session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.RUNNING


def test_register_index_read_failure_falls_back_to_db_scan() -> None:
    sf = _session_factory()
    _add_node(sf, node_id="logical-a", physical_node_id="phys-1")
    _add_instance(sf, app_id="app-running", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    index = _StubIndex(broken=True)

    with sf() as session:
        register_physical_node(session, physical_node_id="phys-1", internal_url="http://10.0.0.1:8100", index=index)
        session.commit()

    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.UNAVAILABLE


def test_register_unbound_never_sweeps_even_with_index() -> None:
    sf = _session_factory()
    _add_instance(sf, app_id="app-running", node_id="logical-a", status=AppInstanceStatus.RUNNING)
    ids = _live_instance_ids(sf)
    index = _StubIndex({"logical-a": {ids["app-running"]}})

    with sf() as session:
        bound, node = register_physical_node(
            session, physical_node_id="phys-ghost", internal_url="http://10.0.0.1:8100", index=index
        )
        session.commit()

    assert bound is False
    assert node is None
    assert index.discarded == []
    with sf() as session:
        assert session.query(AgentAppInstance).one().status == AppInstanceStatus.RUNNING

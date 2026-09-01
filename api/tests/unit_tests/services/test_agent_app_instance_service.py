"""Tests for the control-plane App instance service + node scheduler (Task 10).

Uses a real in-memory SQLite session so the generation-fenced conditional UPDATE
is verified against real rowcount semantics (a stale generation must affect 0
rows). Redis water-marks and the node runtime are faked. Owner-chain resolution
is exercised through an injected resolver so tenant mismatch → 404 is asserted
without the full App/Agent fixtures.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from core.agent_sdk.exceptions import AppInstanceInitializing, AppInstanceMaintenance, AppInstanceUnavailable
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus, Node, NodeStatus
from services.agent_app_instance_service import AgentAppInstanceService


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://")
    Node.__table__.create(engine)
    AgentAppInstance.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


def _seed_instance(
    session_factory,
    *,
    app_id,
    tenant_id="t-1",
    node_id="node-a",
    status=AppInstanceStatus.READY,
    generation=0,
):
    with session_factory() as session:
        inst = AgentAppInstance(
            app_id=app_id,
            tenant_id=tenant_id,
            node_id=node_id,
            status=status,
            generation=generation,
            local_data_path=f"/data/agent-apps/{app_id}",
        )
        session.add(inst)
        node = Node(node_id=node_id, internal_url="http://10.0.0.1:8100", status=NodeStatus.ONLINE)
        session.add(node)
        session.commit()


# --- generation fencing (plan Step 1, real rowcount) ------------------------


def test_stale_generation_write_is_dropped(session_factory) -> None:
    app_id = "11111111-1111-1111-1111-111111111111"
    _seed_instance(session_factory, app_id=app_id, generation=0)
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime())

    ok = service.transition(app_id, AppInstanceStatus.RUNNING, generation=0)
    assert ok is True

    stale = service.transition(app_id, AppInstanceStatus.STOPPED, generation=-1)
    assert stale is False  # old generation affects 0 rows

    with session_factory() as session:
        inst = session.query(AgentAppInstance).filter_by(app_id=app_id).one()
        assert inst.status == AppInstanceStatus.RUNNING  # stale write did not land


# --- resolve_for_request: owner chain + availability (plan Step 1) ----------


def test_resolve_maps_unavailable_to_409(session_factory) -> None:
    app_id = "22222222-2222-2222-2222-222222222222"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.UNAVAILABLE)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
    )
    with pytest.raises(AppInstanceUnavailable):
        service.resolve_for_request(agent_id="a-1", tenant_id="t-1", require_serviceable=True)


def test_resolve_maps_maintenance_to_error(session_factory) -> None:
    app_id = "33333333-3333-3333-3333-333333333333"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.MAINTENANCE)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
    )
    with pytest.raises(AppInstanceMaintenance):
        service.resolve_for_request(agent_id="a-1", tenant_id="t-1", require_serviceable=True)


def test_resolve_maps_initializing_to_distinct_error(session_factory) -> None:
    # initializing is a distinct fault (not unavailable) so the UI shows "starting".
    app_id = "3a3a3a3a-3a3a-3a3a-3a3a-3a3a3a3a3a3a"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
    )
    with pytest.raises(AppInstanceInitializing):
        service.resolve_for_request(agent_id="a-1", tenant_id="t-1", require_serviceable=True)


def test_resolve_owner_chain_mismatch_returns_none(session_factory) -> None:
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: None,  # owner chain says no such app
    )
    resolved = service.resolve_for_request(agent_id="a-x", tenant_id="t-1")
    assert resolved is None


def test_resolve_ready_instance_returns_binding(session_factory) -> None:
    app_id = "44444444-4444-4444-4444-444444444444"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
    )
    resolved = service.resolve_for_request(agent_id="a-1", tenant_id="t-1", require_serviceable=True)
    assert resolved is not None
    assert resolved.app_id == app_id
    assert resolved.node_id == "node-a"


# --- fakes -------------------------------------------------------------------


class _FakeRedis:
    def __init__(self, online: list[NodeResource] | None = None) -> None:
        self._online = online or []
        self.cleared: list[str] = []
        self.set_calls: list[str] = []

    def get_online_nodes(self) -> list[NodeResource]:
        return self._online

    def set_app_runtime(self, app_id, runtime) -> None:
        self.set_calls.append(app_id)

    def clear_app_runtime(self, app_id) -> None:
        self.cleared.append(app_id)


class _FakeRuntime:
    def __init__(self) -> None:
        self.ensured: list[str] = []


class _Node:
    def __init__(self, node_id: str) -> None:
        self.node_id = node_id


class _FakeScheduler:
    def __init__(self, node_id="node-a") -> None:
        self._node_id = node_id

    def pick_node(self):
        return _Node(self._node_id)


# --- create / delete / ensure_running lifecycle ------------------------------


def test_create_instance_persists_ready_after_node_ensure(session_factory) -> None:
    app_id = "55555555-5555-5555-5555-555555555555"
    ensured: list[tuple] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda a, n, d: ensured.append((a, n, d)),
    )
    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.node_id == "node-a"
    assert ensured == [(app_id, "node-a", f"/data/agent-apps/{app_id}")]


def test_create_instance_rolls_back_to_unavailable_on_node_failure(session_factory) -> None:
    app_id = "66666666-6666-6666-6666-666666666666"

    def _boom(a, n, d):
        raise RuntimeError("node ensure failed")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(),
        node_ensure=_boom,
    )
    with pytest.raises(RuntimeError):
        service.create_instance(app_id=app_id, tenant_id="t-1")
    # the row survived but is marked unavailable, not left initializing
    assert service.get_instance(app_id).status == AppInstanceStatus.UNAVAILABLE


def test_delete_instance_removes_row_and_clears_redis(session_factory) -> None:
    app_id = "77777777-7777-7777-7777-777777777777"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    redis = _FakeRedis()
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=redis, runtime=_FakeRuntime())
    service.delete_instance(app_id=app_id)
    assert service.get_instance(app_id) is None
    assert redis.cleared == [app_id]


# --- create_instance idempotency (Celery retry / duplicate signal safe) ------


def _provisioning_service(session_factory, ensured: list[tuple]):
    return AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda a, n, d: ensured.append((a, n, d)),
    )


def test_create_instance_is_idempotent_on_repeat(session_factory) -> None:
    # A duplicate signal / Celery retry must not hit the UNIQUE(app_id) constraint.
    app_id = "88888888-8888-8888-8888-888888888888"
    ensured: list[tuple] = []
    service = _provisioning_service(session_factory, ensured)

    first = service.create_instance(app_id=app_id, tenant_id="t-1")
    second = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert first.status == AppInstanceStatus.READY
    assert second.status == AppInstanceStatus.READY
    # The second call is a no-op: no duplicate node ensure, single row.
    assert ensured == [(app_id, "node-a", f"/data/agent-apps/{app_id}")]
    with session_factory() as session:
        assert session.query(AgentAppInstance).filter_by(app_id=app_id).count() == 1


def test_create_instance_redrives_an_unavailable_row(session_factory) -> None:
    # A prior failed provision (unavailable) is recovered, not duplicated.
    app_id = "99999999-9999-9999-9999-999999999999"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.UNAVAILABLE)
    ensured: list[tuple] = []
    service = _provisioning_service(session_factory, ensured)

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.READY
    # Reused the existing row's node/path, re-drove ensure once.
    assert ensured == [(app_id, "node-a", f"/data/agent-apps/{app_id}")]
    with session_factory() as session:
        assert session.query(AgentAppInstance).filter_by(app_id=app_id).count() == 1


# --- refresh_config: apply a new snapshot by rebuilding the container --------


def _refreshable_service(session_factory, ensured: list[tuple], destroyed: list[str]):
    return AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda a, n, d: ensured.append((a, n, d)),
        node_recreate=lambda a: destroyed.append(a),
    )


def test_refresh_config_destroys_then_reensures_keeping_row(session_factory) -> None:
    # Editing an agent's config must rebuild its container so the new snapshot's
    # env takes effect — destroy the stale container, re-ensure, keep the DB row.
    app_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    ensured: list[tuple] = []
    destroyed: list[str] = []
    service = _refreshable_service(session_factory, ensured, destroyed)

    resolved = service.refresh_config(app_id=app_id)

    assert destroyed == [app_id]  # stale container torn down first
    assert ensured == [(app_id, "node-a", f"/data/agent-apps/{app_id}")]  # rebuilt with fresh env
    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    with session_factory() as session:
        # The instance row survives — only the container is replaced.
        assert session.query(AgentAppInstance).filter_by(app_id=app_id).count() == 1


def test_refresh_config_is_noop_without_instance(session_factory) -> None:
    # No provisioned instance yet (config saved before any preview run): nothing
    # to rebuild — must not call node I/O nor raise.
    ensured: list[tuple] = []
    destroyed: list[str] = []
    service = _refreshable_service(session_factory, ensured, destroyed)

    resolved = service.refresh_config(app_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")

    assert resolved is None
    assert destroyed == []
    assert ensured == []


def test_refresh_config_marks_unavailable_on_rebuild_failure(session_factory) -> None:
    # A node failure during rebuild leaves the instance unavailable (same failure
    # semantics as create), never silently on the stale container.
    app_id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)

    def _boom(a, n, d):
        raise RuntimeError("node ensure failed")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=_boom,
        node_recreate=lambda a: None,
    )

    with pytest.raises(RuntimeError):
        service.refresh_config(app_id=app_id)

    with session_factory() as session:
        inst = session.query(AgentAppInstance).filter_by(app_id=app_id).one()
        assert inst.status == AppInstanceStatus.UNAVAILABLE

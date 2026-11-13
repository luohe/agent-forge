"""Tests for the control-plane App instance service + node scheduler (Task 10).

Uses a real in-memory SQLite session so the generation-fenced conditional UPDATE
is verified against real rowcount semantics (a stale generation must affect 0
rows). Redis water-marks and the node runtime are faked. Owner-chain resolution
is exercised through an injected resolver so tenant mismatch → 404 is asserted
without the full App/Agent fixtures.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from configs import dify_config
from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.exceptions import (
    AppInstanceConfigFault,
    AppInstanceInitializing,
    AppInstanceMaintenance,
    AppInstanceUnavailable,
    NodeConfigFault,
    NodeStaleOperation,
)
from models.agent_app_instance import AgentAppInstance, AgentAppNodeBinding, AppInstanceStatus, Node, NodeStatus
from services.agent_app_instance_service import AgentAppInstanceService, AppliedConfigIdentity

# Expected freshly-allocated paths derive from config (the single source of truth),
# not a hardcoded default — the service resolves apps_root from AGENT_NODE_APPS_ROOT.
_APPS_ROOT = dify_config.AGENT_NODE_APPS_ROOT


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://")
    Node.__table__.create(engine)
    AgentAppInstance.__table__.create(engine)
    AgentAppNodeBinding.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


def _seed_instance(
    session_factory,
    *,
    app_id,
    tenant_id="t-1",
    node_id="node-a",
    status=AppInstanceStatus.READY,
    generation=0,
    runtime_role=RuntimeRole.PREVIEW,
    local_data_path=None,
    applied_config_fingerprint=None,
    fault_code=None,
):
    with session_factory() as session:
        inst = AgentAppInstance(
            app_id=app_id,
            tenant_id=tenant_id,
            runtime_role=runtime_role,
            node_id=node_id,
            status=status,
            generation=generation,
            local_data_path=local_data_path or f"/data/agent-apps/{app_id}",
            applied_config_fingerprint=applied_config_fingerprint,
            fault_code=fault_code,
        )
        session.add(inst)
        if session.get(Node, node_id) is None:
            session.add(Node(node_id=node_id, internal_url="http://10.0.0.1:8100", status=NodeStatus.ONLINE))
        session.commit()


# --- generation fencing (plan Step 1, real rowcount) ------------------------


def test_stale_generation_write_is_dropped(session_factory) -> None:
    app_id = "11111111-1111-1111-1111-111111111111"
    _seed_instance(session_factory, app_id=app_id, generation=0)
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime())

    instance = service.get_instance(app_id)
    assert instance is not None
    ok = service.transition(app_id, AppInstanceStatus.RUNNING, instance_id=instance.instance_id, generation=0)
    assert ok is True

    stale = service.transition(app_id, AppInstanceStatus.STOPPED, instance_id=instance.instance_id, generation=-1)
    assert stale is False  # old generation affects 0 rows

    with session_factory() as session:
        inst = session.query(AgentAppInstance).filter_by(app_id=app_id).one()
        assert inst.status == AppInstanceStatus.RUNNING  # stale write did not land


def test_role_scoped_queries_and_updates_do_not_cross_instances(session_factory) -> None:
    app_id = "12121212-1212-1212-1212-121212121212"
    _seed_instance(session_factory, app_id=app_id, generation=4)
    _seed_instance(
        session_factory,
        app_id=app_id,
        runtime_role=RuntimeRole.PUBLISHED,
        status=AppInstanceStatus.STOPPED,
        generation=9,
        local_data_path=f"/data/agent-apps/published/{app_id}",
    )
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime())

    preview = service.get_instance(app_id)
    published = service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED)

    assert preview is not None
    assert preview.runtime_role is RuntimeRole.PREVIEW
    assert published is not None
    assert published.runtime_role is RuntimeRole.PUBLISHED
    assert service.transition(
        app_id,
        AppInstanceStatus.RUNNING,
        runtime_role=RuntimeRole.PUBLISHED,
        instance_id=published.instance_id,
        generation=9,
    )
    assert service.get_instance(app_id).status == AppInstanceStatus.READY
    assert service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED).status == AppInstanceStatus.RUNNING


def test_generation_claim_is_atomic_and_stale_writeback_is_dropped(session_factory) -> None:
    app_id = "13131313-1313-1313-1313-131313131313"
    _seed_instance(session_factory, app_id=app_id, generation=2)
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime())

    instance = service.get_instance(app_id)
    assert instance is not None
    allowed_from = {AppInstanceStatus.READY}
    assert (
        service.claim_generation(
            app_id,
            instance_id=instance.instance_id,
            expected_generation=2,
            allowed_from=allowed_from,
        )
        == 3
    )
    assert (
        service.claim_generation(
            app_id,
            instance_id=instance.instance_id,
            expected_generation=2,
            allowed_from=allowed_from,
        )
        is None
    )
    assert (
        service.transition(
            app_id,
            AppInstanceStatus.UNAVAILABLE,
            instance_id=instance.instance_id,
            generation=2,
        )
        is False
    )
    assert service.transition(
        app_id,
        AppInstanceStatus.READY,
        instance_id=instance.instance_id,
        generation=3,
        applied_config=AppliedConfigIdentity(
            source_kind="active_snapshot",
            source_id="14141414-1414-1414-1414-141414141414",
            fingerprint="f" * 64,
        ),
    )

    resolved = service.get_instance(app_id)
    assert resolved is not None
    assert resolved.generation == 3
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.applied_config_source_kind == "active_snapshot"
    assert resolved.applied_config_source_id == "14141414-1414-1414-1414-141414141414"
    assert resolved.applied_config_fingerprint == "f" * 64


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
        self.cleared: list[RuntimeInstanceKey] = []
        self.set_calls: list[str] = []

    def get_online_nodes(self) -> list[NodeResource]:
        return self._online

    async def set_app_runtime(self, app_id, runtime) -> None:
        self.set_calls.append(app_id)

    def clear_app_runtime_sync(self, app_id) -> None:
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
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
    )
    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.node_id == "node-a"
    assert resolved.local_data_path == f"{_APPS_ROOT}/preview/{app_id}"
    assert ensured == [(app_id, "node-a")]


# --- agent-node-placement: binding-bound node resolution --------------------


def _seed_binding(session_factory, *, app_id, tenant_id="t-1", node_id):
    with session_factory() as session:
        session.add(AgentAppNodeBinding(app_id=app_id, tenant_id=tenant_id, node_id=node_id))
        session.commit()


def test_create_instance_uses_binding_node_and_skips_scheduler(session_factory) -> None:
    app_id = "77777777-7777-7777-7777-777777777777"
    _seed_binding(session_factory, app_id=app_id, node_id="node-bound")
    ensured: list[str] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-other"),
        node_ensure=lambda operation: ensured.append(operation.node_id),
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")
    assert resolved.node_id == "node-bound"
    assert ensured == ["node-bound"]  # the scheduler's node-other never surfaced


def test_create_instance_legacy_fallback_writes_binding_back(session_factory) -> None:
    app_id = "78787878-7878-7878-7878-787878787878"
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: None,
    )

    service.create_instance(app_id=app_id, tenant_id="t-1")

    with session_factory() as session:
        binding = session.get(AgentAppNodeBinding, app_id)
    assert binding is not None
    assert binding.node_id == "node-a"
    assert binding.tenant_id == "t-1"


def test_create_instance_allocates_non_overlapping_paths_by_role(session_factory) -> None:
    app_id = "56565656-5656-5656-5656-565656565656"
    ensured: list[tuple] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
    )

    preview = service.create_instance(app_id=app_id, tenant_id="t-1")
    published = service.create_instance(app_id=app_id, tenant_id="t-1", runtime_role=RuntimeRole.PUBLISHED)

    assert preview.local_data_path == f"{_APPS_ROOT}/preview/{app_id}"
    assert published.local_data_path == f"{_APPS_ROOT}/published/{app_id}"
    assert not preview.local_data_path.startswith(f"{published.local_data_path}/")
    assert not published.local_data_path.startswith(f"{preview.local_data_path}/")
    assert service.get_instance(app_id).runtime_role is RuntimeRole.PREVIEW
    assert service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED).runtime_role is RuntimeRole.PUBLISHED


def test_create_instance_rolls_back_to_unavailable_on_node_failure(session_factory) -> None:
    app_id = "66666666-6666-6666-6666-666666666666"

    def _boom(operation):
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


def test_resolve_and_lifecycle_methods_default_to_preview_with_two_roles(session_factory) -> None:
    app_id = "74747474-7474-7474-7474-747474747474"
    _seed_instance(session_factory, app_id=app_id, generation=1)
    _seed_instance(
        session_factory,
        app_id=app_id,
        runtime_role=RuntimeRole.PUBLISHED,
        generation=5,
        local_data_path=f"/data/agent-apps/published/{app_id}",
    )
    ensured: list[tuple] = []
    destroyed: list[str] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
        node_recreate=lambda operation: destroyed.append(operation.key.app_id),
    )

    assert service.resolve_for_request(agent_id="agent-1", tenant_id="t-1").runtime_role is RuntimeRole.PREVIEW
    assert service.ensure_running(app_id=app_id).runtime_role is RuntimeRole.PREVIEW
    assert service.refresh_config(app_id=app_id, tenant_id="t-1").runtime_role is RuntimeRole.PREVIEW
    assert service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED).generation == 5
    assert service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED).status == AppInstanceStatus.READY


def test_delete_instance_removes_only_requested_role(session_factory) -> None:
    app_id = "76767676-7676-7676-7676-767676767676"
    _seed_instance(session_factory, app_id=app_id)
    _seed_instance(
        session_factory,
        app_id=app_id,
        runtime_role=RuntimeRole.PUBLISHED,
        local_data_path=f"/data/agent-apps/published/{app_id}",
    )
    redis = _FakeRedis()
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=redis, runtime=_FakeRuntime())

    service.delete_instance(app_id=app_id, runtime_role=RuntimeRole.PUBLISHED)

    assert service.get_instance(app_id) is not None
    assert service.get_instance(app_id, runtime_role=RuntimeRole.PUBLISHED) is None
    assert redis.cleared == [RuntimeInstanceKey(app_id=app_id, role=RuntimeRole.PUBLISHED)]


@pytest.mark.parametrize(
    ("updated_at", "generation"),
    [
        (datetime(2026, 9, 8, 11, 59, 0), 4),
        (datetime(2026, 9, 8, 11, 50, 0), 7),
    ],
)
def test_delete_instance_removes_fresh_or_stale_initializing_row_and_fences_worker(
    session_factory,
    updated_at,
    generation,
) -> None:
    app_id = f"78787878-7878-7878-7878-{generation:012d}"
    _seed_instance(
        session_factory,
        app_id=app_id,
        status=AppInstanceStatus.INITIALIZING,
        generation=generation,
    )
    with session_factory() as session:
        session.query(AgentAppInstance).filter_by(app_id=app_id).update({"updated_at": updated_at})
        session.commit()
    redis = _FakeRedis()
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=redis,
        runtime=_FakeRuntime(),
        clock=lambda: datetime(2026, 9, 8, 12, 0, 0),
    )

    deleting = service.get_instance(app_id)
    assert deleting is not None
    service.delete_instance(app_id=app_id)

    assert service.get_instance(app_id) is None
    assert redis.cleared == [RuntimeInstanceKey(app_id=app_id, role=RuntimeRole.PREVIEW)]
    assert (
        service.transition(
            app_id,
            AppInstanceStatus.READY,
            instance_id=deleting.instance_id,
            generation=generation,
        )
        is False
    )


def test_deleted_instance_id_cannot_finalize_recreated_same_generation(session_factory) -> None:
    app_id = "79797979-7979-7979-7979-797979797979"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=0)
    redis = _FakeRedis()
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=redis, runtime=_FakeRuntime())
    deleted = service.get_instance(app_id)
    assert deleted is not None

    service.delete_instance(app_id=app_id)
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=0)
    recreated = service.get_instance(app_id)
    assert recreated is not None
    assert recreated.instance_id != deleted.instance_id

    assert (
        service.transition(
            app_id,
            AppInstanceStatus.READY,
            instance_id=deleted.instance_id,
            generation=0,
        )
        is False
    )
    current = service.get_instance(app_id)
    assert current is not None
    assert current.instance_id == recreated.instance_id
    assert current.status == AppInstanceStatus.INITIALIZING
    assert current.generation == 0


def test_delete_instance_removes_row_and_clears_redis(session_factory) -> None:
    app_id = "77777777-7777-7777-7777-777777777777"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    redis = _FakeRedis()
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=redis, runtime=_FakeRuntime())
    service.delete_instance(app_id=app_id)
    assert service.get_instance(app_id) is None
    assert redis.cleared == [RuntimeInstanceKey(app_id=app_id, role=RuntimeRole.PREVIEW)]


def test_delete_instance_waits_for_cleanup_before_removing_fenced_row(session_factory) -> None:
    app_id = "71717171-7171-7171-7171-717171717171"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=4)
    redis = _FakeRedis()
    events: list[str] = []
    service = None

    def cleanup(operation) -> None:
        assert service is not None
        assert operation.is_current()
        assert service.get_instance(app_id) is not None
        events.append(f"cleanup:{operation.key.role.value}:{operation.instance_id}:{operation.generation}")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=redis,
        runtime=_FakeRuntime(),
        node_cleanup=cleanup,
    )
    instance = service.get_instance(app_id)
    assert instance is not None

    service.delete_instance(app_id=app_id)

    assert events == [f"cleanup:preview:{instance.instance_id}:4"]
    assert service.get_instance(app_id) is None
    assert redis.cleared == [RuntimeInstanceKey(app_id=app_id, role=RuntimeRole.PREVIEW)]


def test_stale_delete_operation_is_noop_and_does_not_clear_current_role(session_factory) -> None:
    app_id = "72727272-7272-7272-7272-727272727272"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=2)
    redis = _FakeRedis()
    service = AgentAppInstanceService(session_factory=session_factory, redis_state=redis, runtime=_FakeRuntime())
    stale = service.get_instance(app_id)
    assert stale is not None

    with session_factory() as session:
        session.query(AgentAppInstance).filter_by(app_id=app_id).update({"generation": 3})
        session.commit()

    service.cleanup_instance(stale)

    current = service.get_instance(app_id)
    assert current is not None
    assert current.generation == 3
    assert redis.cleared == []


def test_cleanup_superseded_during_node_destroy_does_not_delete_or_clear_current_generation(session_factory) -> None:
    app_id = "73737373-7373-7373-7373-737373737373"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=2)
    redis = _FakeRedis()

    def superseding_cleanup(operation) -> None:
        with session_factory() as session:
            session.query(AgentAppInstance).filter_by(
                id=operation.instance_id,
                app_id=operation.key.app_id,
                runtime_role=operation.key.role,
                generation=operation.generation,
            ).update({"generation": 3})
            session.commit()

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=redis,
        runtime=_FakeRuntime(),
        node_cleanup=superseding_cleanup,
    )

    assert service.delete_instance(app_id=app_id) is False

    current = service.get_instance(app_id)
    assert current is not None
    assert current.generation == 3
    assert redis.cleared == []


# --- create_instance idempotency (Celery retry / duplicate signal safe) ------


def _provisioning_service(session_factory, ensured: list[tuple]):
    return AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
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
    assert ensured == [(app_id, "node-a")]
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
    assert ensured == [(app_id, "node-a")]
    with session_factory() as session:
        assert session.query(AgentAppInstance).filter_by(app_id=app_id).count() == 1


# --- refresh_config: apply a new snapshot by rebuilding the container --------


def _refreshable_service(session_factory, ensured: list[tuple], destroyed: list[str]):
    return AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
        node_recreate=lambda operation: destroyed.append(operation.key.app_id),
    )


def test_refresh_config_destroys_then_reensures_keeping_row(session_factory) -> None:
    # Editing an agent's config must rebuild its container so the new snapshot's
    # env takes effect — destroy the stale container, re-ensure, keep the DB row.
    app_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    ensured: list[tuple] = []
    destroyed: list[str] = []
    service = _refreshable_service(session_factory, ensured, destroyed)

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert destroyed == [app_id]  # stale container torn down first
    assert ensured == [(app_id, "node-a")]  # same instance row re-ensured
    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.local_data_path == f"/data/agent-apps/{app_id}"  # persisted legacy path is preserved
    with session_factory() as session:
        # The instance row survives — only the container is replaced.
        assert session.query(AgentAppInstance).filter_by(app_id=app_id).count() == 1


def test_refresh_config_skips_recreate_when_live_fingerprint_matches(session_factory) -> None:
    # A second queued rebuild observes the fingerprint the first task already
    # wrote. It must return the live row instead of claiming another generation.
    app_id = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
    _seed_instance(
        session_factory,
        app_id=app_id,
        status=AppInstanceStatus.READY,
        generation=4,
        applied_config_fingerprint="fingerprint-current",
    )
    ensured: list[str] = []
    destroyed: list[str] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda operation: ensured.append(operation.key.app_id),
        node_recreate=lambda operation: destroyed.append(operation.key.app_id),
        desired_fingerprint=lambda _app_id, _tenant_id, _role: "fingerprint-current",
    )

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert destroyed == []
    assert ensured == []
    assert resolved is not None
    assert resolved.generation == 4
    assert resolved.status == AppInstanceStatus.READY


def test_refresh_config_still_ensures_unavailable_instance_when_fingerprint_matches(session_factory) -> None:
    # A matching fingerprint only means the config is current. An unavailable row
    # has no container, so refresh must still provision one.
    app_id = "ffffffff-ffff-ffff-ffff-ffffffffffff"
    _seed_instance(
        session_factory,
        app_id=app_id,
        status=AppInstanceStatus.UNAVAILABLE,
        generation=3,
        applied_config_fingerprint="fingerprint-current",
    )
    ensured: list[str] = []
    destroyed: list[str] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: ensured.append(operation.key.app_id),
        node_recreate=lambda operation: destroyed.append(operation.key.app_id),
        desired_fingerprint=lambda _app_id, _tenant_id, _role: "fingerprint-current",
    )

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert destroyed == []
    assert ensured == [app_id]
    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.generation == 4


def test_refresh_config_provisions_when_no_instance_yet(session_factory) -> None:
    # First publish of a role never provisioned: recreate has no container to
    # rebuild, so refresh_config must fall back to a full provision (create →
    # ensure), not no-op. Otherwise the published container is never created.
    ensured: list[tuple] = []
    service = _provisioning_service(session_factory, ensured)

    resolved = service.refresh_config(app_id="bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", tenant_id="t-1")

    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.local_data_path == f"{_APPS_ROOT}/preview/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    # A container was ensured (created), not recreated against a missing one.
    assert ensured == [("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "node-a")]


def test_refresh_config_provisions_when_instance_unavailable(session_factory) -> None:
    # A node restart sweeps the container while its row lingers UNAVAILABLE. recreate
    # would 409 on the absent container and loop; refresh_config must fall back to a
    # full provision (ensure a fresh container) instead of recreating a ghost.
    app_id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.UNAVAILABLE, generation=3)
    ensured: list[tuple] = []
    destroyed: list[str] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: ensured.append(operation.key.app_id),
        node_recreate=lambda operation: destroyed.append(operation.key.app_id),
    )

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert ensured == [app_id]  # ensured a fresh container
    assert destroyed == []  # never recreated the swept container


def test_refresh_config_ensures_when_recreate_is_stale(session_factory) -> None:
    # recreate's destroy found nothing on the node (stale_runtime_instance): the
    # container was already gone, so recreate is a no-op. refresh must still ensure
    # a fresh container rather than leaving the row INITIALIZING with nothing.
    app_id = "cdcdcdcd-cdcd-cdcd-cdcd-cdcdcdcdcdcd"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=5)

    def _stale_recreate(operation):
        raise NodeStaleOperation("stale_runtime_instance")

    ensured: list[tuple] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda operation: ensured.append(operation.key.app_id),
        node_recreate=_stale_recreate,
    )

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert ensured == [app_id]  # fell through to ensure, not stuck INITIALIZING
    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.generation == 6


def test_refresh_config_marks_unavailable_when_recreate_fails(session_factory) -> None:
    app_id = "bcbcbcbc-bcbc-bcbc-bcbc-bcbcbcbcbcbc"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=6)

    def _recreate_failure(operation):
        raise RuntimeError("node recreate failed")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_recreate=_recreate_failure,
    )

    with pytest.raises(RuntimeError, match="node recreate failed"):
        service.refresh_config(app_id=app_id, tenant_id="t-1")

    resolved = service.get_instance(app_id)
    assert resolved is not None
    assert resolved.generation == 7
    assert resolved.status == AppInstanceStatus.UNAVAILABLE


def test_fresh_initializing_generation_cannot_be_claimed_again(session_factory) -> None:
    app_id = "bdbdbdbd-bdbd-bdbd-bdbd-bdbdbdbdbdbd"
    now = datetime(2026, 9, 8, 12, 0, 0)
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=8)
    with session_factory() as session:
        session.query(AgentAppInstance).filter_by(app_id=app_id).update({"updated_at": now})
        session.commit()
    ensured: list[tuple] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(),
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
        clock=lambda: now + timedelta(minutes=4),
        initializing_lease=timedelta(minutes=5),
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.generation == 8
    assert resolved.status == AppInstanceStatus.INITIALIZING
    assert ensured == []


def test_stale_initializing_generation_is_reclaimed_and_ensured(session_factory) -> None:
    app_id = "bfbfbfbf-bfbf-bfbf-bfbf-bfbfbfbfbfbf"
    now = datetime(2026, 9, 8, 12, 0, 0)
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=8)
    with session_factory() as session:
        original_id = session.query(AgentAppInstance.id).filter_by(app_id=app_id).scalar()
        session.query(AgentAppInstance).filter_by(app_id=app_id).update({"updated_at": now - timedelta(minutes=6)})
        session.commit()
    ensured: list[tuple] = []
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(),
        node_ensure=lambda operation: ensured.append(
            (operation.key.app_id, operation.node_id)
        ),
        clock=lambda: now,
        initializing_lease=timedelta(minutes=5),
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.generation == 9
    assert resolved.status == AppInstanceStatus.READY
    assert ensured == [(app_id, "node-a")]
    assert (
        service.transition(
            app_id,
            AppInstanceStatus.UNAVAILABLE,
            instance_id=original_id,
            generation=8,
        )
        is False
    )


def test_stale_initializing_recovery_failure_is_fenced_unavailable(session_factory) -> None:
    app_id = "b0b0b0b0-b0b0-b0b0-b0b0-b0b0b0b0b0b0"
    now = datetime(2026, 9, 8, 12, 0, 0)
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=2)
    with session_factory() as session:
        session.query(AgentAppInstance).filter_by(app_id=app_id).update({"updated_at": now - timedelta(minutes=6)})
        session.commit()

    def _ensure_failure(operation):
        raise RuntimeError("recovery ensure failed")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(),
        node_ensure=_ensure_failure,
        clock=lambda: now,
        initializing_lease=timedelta(minutes=5),
    )

    with pytest.raises(RuntimeError, match="recovery ensure failed"):
        service.create_instance(app_id=app_id, tenant_id="t-1")

    resolved = service.get_instance(app_id)
    assert resolved is not None
    assert resolved.generation == 3
    assert resolved.status == AppInstanceStatus.UNAVAILABLE


def test_stale_operation_is_guarded_before_external_side_effect_after_recreate(session_factory) -> None:
    app_id = "b1b1b1b1-b1b1-b1b1-b1b1-b1b1b1b1b1b1"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=0)
    captured = []
    service = None

    def _delete_recreate_then_attempt_side_effect(operation):
        assert service is not None
        service.delete_instance(app_id=app_id)
        _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.INITIALIZING, generation=0)
        if operation.is_current():
            captured.append(operation)

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=_delete_recreate_then_attempt_side_effect,
    )

    resolved = service.ensure_running(app_id=app_id)

    assert captured == []
    assert resolved is not None
    assert resolved.generation == 0
    assert resolved.status == AppInstanceStatus.INITIALIZING


def test_stale_finalize_returns_current_inflight_state(session_factory) -> None:
    app_id = "bebebebe-bebe-bebe-bebe-bebebebebebe"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=2)
    service = None

    def _supersede_after_ensure(operation):
        assert service is not None
        with session_factory() as session:
            session.query(AgentAppInstance).filter_by(app_id=app_id).update(
                {"generation": 4, "status": AppInstanceStatus.INITIALIZING}
            )
            session.commit()

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=_supersede_after_ensure,
    )

    resolved = service.ensure_running(app_id=app_id)

    assert resolved is not None
    assert resolved.generation == 4
    assert resolved.status == AppInstanceStatus.INITIALIZING


def test_refresh_config_marks_unavailable_on_rebuild_failure(session_factory) -> None:
    # A node failure during rebuild leaves the instance unavailable (same failure
    # semantics as create), never silently on the stale container.
    app_id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)

    def _boom(operation):
        raise RuntimeError("node ensure failed")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=_boom,
        node_recreate=lambda operation: None,
    )

    with pytest.raises(RuntimeError):
        service.refresh_config(app_id=app_id, tenant_id="t-1")

    with session_factory() as session:
        inst = session.query(AgentAppInstance).filter_by(app_id=app_id).one()
        assert inst.status == AppInstanceStatus.UNAVAILABLE


# --- C6 端1c: finalize writes back the applied config fingerprint ------------


def test_create_instance_writes_back_applied_config_from_node_ensure(session_factory) -> None:
    # node_ensure returns the config identity it actually injected; finalize must
    # persist it so the drift check has an "applied" side to compare against.
    app_id = "ca000000-0000-0000-0000-000000000001"
    applied = AppliedConfigIdentity(source_kind="active_snapshot", source_id="snap-1", fingerprint="a" * 64)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: applied,
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.READY
    assert resolved.applied_config_source_kind == "active_snapshot"
    assert resolved.applied_config_source_id == "snap-1"
    assert resolved.applied_config_fingerprint == "a" * 64


def test_create_instance_leaves_applied_config_none_when_node_ensure_returns_none(session_factory) -> None:
    # A bare ensure (no returned identity) keeps applied_config NULL — nothing to
    # write, and the drift check treats a missing applied as "unknown".
    app_id = "ca000000-0000-0000-0000-000000000002"
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: None,
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.READY
    assert resolved.applied_config_fingerprint is None


def test_refresh_config_writes_back_applied_config_from_node_ensure(session_factory) -> None:
    # A rebuild triggered by a config save must record the NEW fingerprint, so a
    # subsequent request sees applied == desired and stops re-triggering drift.
    app_id = "ca000000-0000-0000-0000-000000000003"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    applied = AppliedConfigIdentity(source_kind="active_snapshot", source_id="snap-2", fingerprint="b" * 64)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda operation: applied,
        node_recreate=lambda operation: None,
    )

    resolved = service.refresh_config(app_id=app_id, tenant_id="t-1")

    assert resolved is not None
    assert resolved.status == AppInstanceStatus.READY
    assert resolved.applied_config_fingerprint == "b" * 64


def test_ensure_running_writes_back_applied_config_from_node_ensure(session_factory) -> None:
    app_id = "ca000000-0000-0000-0000-000000000004"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    applied = AppliedConfigIdentity(source_kind="active_snapshot", source_id="snap-3", fingerprint="c" * 64)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_ensure=lambda operation: applied,
    )

    resolved = service.ensure_running(app_id=app_id)

    assert resolved is not None
    assert resolved.applied_config_fingerprint == "c" * 64


# --- reverse index write-through hooks (agent-node-db-decouple ADR-3) -------


class _StubIndex:
    def __init__(self, *, broken: bool = False) -> None:
        self.added: list[tuple[str, str]] = []
        self.discarded: list[tuple[str, str]] = []
        self._broken = broken

    def add(self, node_id: str, instance_id: str) -> None:
        if self._broken:
            raise ConnectionError("redis down")
        self.added.append((node_id, instance_id))

    def discard(self, node_id: str, instance_id: str) -> None:
        if self._broken:
            raise ConnectionError("redis down")
        self.discarded.append((node_id, instance_id))


def test_transition_adds_live_and_discards_departed_members(session_factory) -> None:
    app_id = "d1000000-0000-0000-0000-000000000001"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    index = _StubIndex()
    service = AgentAppInstanceService(
        session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime(), node_index=index
    )
    instance = service.get_instance(app_id)
    assert instance is not None

    assert service.transition(app_id, AppInstanceStatus.RUNNING, instance_id=instance.instance_id, generation=0)
    assert index.added == [("node-a", instance.instance_id)]
    assert index.discarded == []

    assert service.transition(app_id, AppInstanceStatus.UNAVAILABLE, instance_id=instance.instance_id, generation=0)
    assert index.discarded == [("node-a", instance.instance_id)]


def test_transition_with_stale_generation_never_touches_index(session_factory) -> None:
    app_id = "d1000000-0000-0000-0000-000000000002"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.RUNNING, generation=5)
    index = _StubIndex()
    service = AgentAppInstanceService(
        session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime(), node_index=index
    )
    instance = service.get_instance(app_id)
    assert instance is not None

    assert not service.transition(app_id, AppInstanceStatus.UNAVAILABLE, instance_id=instance.instance_id, generation=4)
    assert index.added == []
    assert index.discarded == []


def test_generation_claim_discards_membership(session_factory) -> None:
    app_id = "d1000000-0000-0000-0000-000000000003"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY, generation=2)
    index = _StubIndex()
    service = AgentAppInstanceService(
        session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime(), node_index=index
    )
    instance = service.get_instance(app_id)
    assert instance is not None

    claimed = service.claim_generation(
        app_id,
        instance_id=instance.instance_id,
        expected_generation=2,
        allowed_from={AppInstanceStatus.READY},
    )

    assert claimed == 3
    assert index.discarded == [("node-a", instance.instance_id)]


def test_cleanup_discards_membership(session_factory) -> None:
    app_id = "d1000000-0000-0000-0000-000000000004"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.UNAVAILABLE)
    index = _StubIndex()
    service = AgentAppInstanceService(
        session_factory=session_factory, redis_state=_FakeRedis(), runtime=_FakeRuntime(), node_index=index
    )

    assert service.delete_instance(app_id=app_id)

    assert len(index.discarded) == 1
    assert index.discarded[0][0] == "node-a"


def test_index_failure_never_breaks_the_lifecycle(session_factory) -> None:
    app_id = "d1000000-0000-0000-0000-000000000005"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_index=_StubIndex(broken=True),
    )
    instance = service.get_instance(app_id)
    assert instance is not None

    assert service.transition(app_id, AppInstanceStatus.RUNNING, instance_id=instance.instance_id, generation=0)
    assert service.get_instance(app_id).status == AppInstanceStatus.RUNNING


# --- terminal fault classification (decision 2/4) ---------------------------


def test_create_instance_persists_fault_code_on_node_config_fault(session_factory) -> None:
    # A permanent node rejection must not raise past create_instance (which would
    # loop the Celery task); it lands the terminal fault_code and returns UNAVAILABLE.
    app_id = "cf000000-0000-0000-0000-000000000001"

    def _config_fault(operation):
        raise NodeConfigFault("invalid_lifecycle_body")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=_config_fault,
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.UNAVAILABLE
    assert resolved.fault_code == "invalid_lifecycle_body"


def test_create_instance_returns_current_row_on_stale_operation(session_factory) -> None:
    # A superseded/unknown ensure is a no-op, not a failure: no state change.
    app_id = "cf000000-0000-0000-0000-000000000002"

    def _stale(operation):
        raise NodeStaleOperation("stale_runtime_instance")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=_stale,
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.INITIALIZING
    assert resolved.fault_code is None


def test_resolve_maps_terminal_fault_to_config_fault(session_factory) -> None:
    app_id = "cf000000-0000-0000-0000-000000000003"
    _seed_instance(
        session_factory,
        app_id=app_id,
        status=AppInstanceStatus.UNAVAILABLE,
        fault_code="forbidden_runtime_env",
    )
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        app_resolver=lambda tenant_id, agent_id: app_id,
    )
    with pytest.raises(AppInstanceConfigFault):
        service.resolve_for_request(agent_id="a-1", tenant_id="t-1", require_serviceable=True)


def test_explicit_rebuild_clears_terminal_fault(session_factory) -> None:
    # claim_generation re-arms one attempt by clearing fault_code; reaching READY
    # also clears it, so a working rebuild fully recovers a faulted row.
    app_id = "cf000000-0000-0000-0000-000000000004"
    _seed_instance(
        session_factory,
        app_id=app_id,
        status=AppInstanceStatus.UNAVAILABLE,
        fault_code="invalid_runtime_role",
    )
    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        scheduler=_FakeScheduler(node_id="node-a"),
        node_ensure=lambda operation: None,
    )

    resolved = service.create_instance(app_id=app_id, tenant_id="t-1")

    assert resolved.status == AppInstanceStatus.READY
    assert resolved.fault_code is None


def test_cleanup_drops_row_on_stale_operation(session_factory) -> None:
    # The node already holds nothing for this instance; the binding drops silently.
    app_id = "cf000000-0000-0000-0000-000000000005"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)

    def _stale_cleanup(operation):
        raise NodeStaleOperation("stale_runtime_instance")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_cleanup=_stale_cleanup,
    )

    assert service.delete_instance(app_id=app_id) is True
    assert service.get_instance(app_id) is None


def test_cleanup_drops_row_on_config_fault(session_factory) -> None:
    # Teardown rejected: the row is still deleted (a correct console never sends a
    # malformed destroy); only a warning is logged for the orphaned node resources.
    app_id = "cf000000-0000-0000-0000-000000000006"
    _seed_instance(session_factory, app_id=app_id, status=AppInstanceStatus.READY)

    def _config_fault_cleanup(operation):
        raise NodeConfigFault("invalid_lifecycle_body")

    service = AgentAppInstanceService(
        session_factory=session_factory,
        redis_state=_FakeRedis(),
        runtime=_FakeRuntime(),
        node_cleanup=_config_fault_cleanup,
    )

    assert service.delete_instance(app_id=app_id) is True
    assert service.get_instance(app_id) is None

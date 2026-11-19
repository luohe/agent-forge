"""Tests for AgentAppNodeBindingService (agent-node-placement FR-1/FR-3).

SQLite stands in for PostgreSQL; ``FOR UPDATE`` row locking is a PG runtime
concern (verified in integration), here the check-then-insert semantics and
every rejection branch are covered with a faked sync Redis read layer.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from controllers.console.agent.error import (
    AgentNodeNotAvailableHTTPError,
    AgentNodeNotFoundHTTPError,
)
from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from models.agent_app_instance import AgentAppNodeBinding, Node, NodeStatus, ServiceState
from services.agent_app_node_binding_service import AgentAppNodeBindingService

TENANT = "11111111-1111-1111-1111-111111111111"
OTHER_TENANT = "22222222-2222-2222-2222-222222222222"
APP = "33333333-3333-3333-3333-333333333333"


class _FakeRuntimeState:
    """Sync Redis reads with scripted answers."""

    def __init__(self, *, heartbeat: bool = True, resource: NodeResource | None = None) -> None:
        self._heartbeat = heartbeat
        self._resource = resource

    def heartbeat_alive_sync(self, node_id: str) -> bool:
        return self._heartbeat

    def get_node_resource_sync(self, node_id: str) -> NodeResource | None:
        return self._resource


_HEALTHY = _FakeRuntimeState(resource=NodeResource(node_id="node-a", disk_free_pct=50.0, disk_free_gb=100.0))


def _seed_node(
    session: Session,
    node_id: str = "node-a",
    *,
    status: NodeStatus = NodeStatus.ONLINE,
    allowed_tenants: str = "",
    max_apps: int | None = None,
    display_name: str | None = None,
    bound: bool = True,
    service_state: ServiceState = ServiceState.SERVING,
    deployment_enabled: bool = True,
) -> None:
    session.add(
        Node(
            node_id=node_id,
            internal_url="http://10.0.0.1:8100",
            status=status,
            allowed_tenants=allowed_tenants,
            max_apps=max_apps,
            display_name=display_name,
            # agent-node-logical-binding: the selector only shows effective
            # deployable nodes (bound + serving + deployment enabled). Existing
            # cases seed placeable nodes, so they default to a bound identity.
            physical_node_id=f"phys-{node_id}" if bound else None,
            service_state=service_state,
            deployment_enabled=deployment_enabled,
        )
    )
    session.commit()


def _service(session: Session, runtime_state=None) -> AgentAppNodeBindingService:
    return AgentAppNodeBindingService(session, runtime_state=runtime_state or _HEALTHY)


def test_bind_success_reserves_slot(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    binding = _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")

    assert binding.node_id == "node-a"
    assert binding.app_id == APP
    assert binding.tenant_id == TENANT
    assert sqlite_session.get(AgentAppNodeBinding, APP) is not None


def test_bind_unknown_node_raises_not_found(sqlite_session: Session) -> None:
    with pytest.raises(AgentNodeNotFoundHTTPError) as exc:
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="ghost")
    assert exc.value.code == 404


def test_bind_hidden_tenant_raises_not_found(sqlite_session: Session) -> None:
    # Anti-enumeration: a node that does not whitelist this tenant is a 404,
    # indistinguishable from a missing node.
    _seed_node(sqlite_session, allowed_tenants=OTHER_TENANT)
    with pytest.raises(AgentNodeNotFoundHTTPError):
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")


def test_bind_whitelisted_tenant_succeeds(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, allowed_tenants=f"{OTHER_TENANT},{TENANT}")
    binding = _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")
    assert binding.node_id == "node-a"


def test_bind_offline_node_raises_unavailable(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, status=NodeStatus.OFFLINE)
    with pytest.raises(AgentNodeNotAvailableHTTPError) as exc:
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")
    assert exc.value.code == 409


def test_bind_service_state_offline_raises_unavailable(sqlite_session: Session) -> None:
    # CR F1: admin-offlined (service_state=offline) but status=ONLINE node must not accept
    # placements — the selector filters it, the explicit node_id path must too.
    _seed_node(sqlite_session, status=NodeStatus.ONLINE, service_state=ServiceState.OFFLINE)
    with pytest.raises(AgentNodeNotAvailableHTTPError) as exc:
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")
    assert exc.value.code == 409


def test_bind_deployment_disabled_raises_unavailable(sqlite_session: Session) -> None:
    # CR F1: deployment_enabled=false is the admin's leave-pool switch (FR-4); new apps
    # must not be placed via the explicit node_id path either.
    _seed_node(sqlite_session, status=NodeStatus.ONLINE, deployment_enabled=False)
    with pytest.raises(AgentNodeNotAvailableHTTPError) as exc:
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")
    assert exc.value.code == 409


def test_bind_dead_heartbeat_raises_unavailable(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    dead = _FakeRuntimeState(
        heartbeat=False, resource=NodeResource(node_id="node-a", disk_free_pct=50.0, disk_free_gb=100.0)
    )
    with pytest.raises(AgentNodeNotAvailableHTTPError):
        _service(sqlite_session, runtime_state=dead).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")


def test_bind_missing_resource_watermark_raises_unavailable(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    with pytest.raises(AgentNodeNotAvailableHTTPError):
        _service(sqlite_session, runtime_state=_FakeRuntimeState(resource=None)).validate_and_bind(
            tenant_id=TENANT, app_id=APP, node_id="node-a"
        )


def test_bind_low_disk_raises_unavailable(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    # Default AGENT_NODE_DISK_MIN_FREE_GB = 5.
    low = _FakeRuntimeState(resource=NodeResource(node_id="node-a", disk_free_pct=0.7, disk_free_gb=4.99))
    with pytest.raises(AgentNodeNotAvailableHTTPError):
        _service(sqlite_session, runtime_state=low).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")


def test_bind_disk_guard_disabled_at_zero_threshold(sqlite_session: Session, monkeypatch) -> None:
    _seed_node(sqlite_session)
    monkeypatch.setattr("services.agent_app_node_binding_service.dify_config.AGENT_NODE_DISK_MIN_FREE_GB", 0.0)
    low = _FakeRuntimeState(resource=NodeResource(node_id="node-a", disk_free_pct=0.7, disk_free_gb=0.1))
    binding = _service(sqlite_session, runtime_state=low).validate_and_bind(
        tenant_id=TENANT, app_id=APP, node_id="node-a"
    )
    assert binding.node_id == "node-a"


def test_bind_quota_full_raises_unavailable(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, max_apps=1)
    _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")
    with pytest.raises(AgentNodeNotAvailableHTTPError):
        _service(sqlite_session).validate_and_bind(
            tenant_id=TENANT, app_id="44444444-4444-4444-4444-444444444444", node_id="node-a"
        )


def test_bind_unlimited_quota_accepts_many(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, max_apps=None)
    for index in range(5):
        app_id = f"33333333-3333-3333-3333-3333333333{index:02d}"
        _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=app_id, node_id="node-a")
    assert sqlite_session.query(AgentAppNodeBinding).count() == 5


def test_remaining_slots_clamps_to_zero_when_quota_shrinks(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, max_apps=2)
    for index in range(3):
        sqlite_session.add(
            AgentAppNodeBinding(
                app_id=f"33333333-3333-3333-3333-3333333333{index:02d}", tenant_id=TENANT, node_id="node-a"
            )
        )
    sqlite_session.commit()

    node = sqlite_session.get(Node, "node-a")
    assert _service(sqlite_session).remaining_slots(node) == 0


def test_remaining_slots_none_means_unlimited(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, max_apps=None)
    node = sqlite_session.get(Node, "node-a")
    assert _service(sqlite_session).remaining_slots(node) is None


def test_list_visible_nodes_filters_by_tenant_and_flattens_status(sqlite_session: Session) -> None:
    _seed_node(sqlite_session, "node-open")
    _seed_node(sqlite_session, "node-named", display_name="生产机-A")
    _seed_node(sqlite_session, "node-other", allowed_tenants=OTHER_TENANT)

    views = {view.node_id: view for view in _service(sqlite_session).list_visible_nodes(TENANT)}

    assert set(views) == {"node-open", "node-named"}
    assert views["node-open"].display_name == "node-open"  # NULL display_name falls back to node_id
    assert views["node-named"].display_name == "生产机-A"
    assert views["node-open"].online is True
    assert views["node-open"].heartbeat_alive is True
    assert views["node-open"].remaining_slots is None
    assert views["node-open"].disk_free_gb == 100.0


def test_list_visible_nodes_null_disk_when_no_watermark(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    no_watermark = _FakeRuntimeState(resource=None)
    views = _service(sqlite_session, runtime_state=no_watermark).list_visible_nodes(TENANT)
    assert views[0].disk_free_gb is None


def test_list_visible_nodes_shows_bound_serving_deployable_node(sqlite_session: Session) -> None:
    # agent-node-logical-binding §6: bound + serving + deployment-enabled = the
    # only kind of logical node the placement selector may return.
    _seed_node(sqlite_session, "node-deployable")

    views = _service(sqlite_session).list_visible_nodes(TENANT)

    assert [view.node_id for view in views] == ["node-deployable"]


def test_list_visible_nodes_hides_unbound_node(sqlite_session: Session) -> None:
    # physical_node_id NULL: never placed, even when the row is otherwise fine.
    _seed_node(sqlite_session, "node-bound")
    _seed_node(sqlite_session, "node-unbound", bound=False, status=NodeStatus.OFFLINE)

    views = _service(sqlite_session).list_visible_nodes(TENANT)

    assert [view.node_id for view in views] == ["node-bound"]


def test_list_visible_nodes_hides_offline_service_state(sqlite_session: Session) -> None:
    # Admin took the node offline (FR-5): existing apps stop, new placement hidden.
    _seed_node(sqlite_session, "node-serving")
    _seed_node(sqlite_session, "node-offline", service_state=ServiceState.OFFLINE)

    views = _service(sqlite_session).list_visible_nodes(TENANT)

    assert [view.node_id for view in views] == ["node-serving"]


def test_list_visible_nodes_hides_deployment_disabled(sqlite_session: Session) -> None:
    # deployment_enabled=false (FR-4): existing apps keep running, selector hides it.
    _seed_node(sqlite_session, "node-enabled")
    _seed_node(sqlite_session, "node-disabled", deployment_enabled=False)

    views = _service(sqlite_session).list_visible_nodes(TENANT)

    assert [view.node_id for view in views] == ["node-enabled"]


def test_delete_binding_releases_slot(sqlite_session: Session) -> None:
    _seed_node(sqlite_session)
    _service(sqlite_session).validate_and_bind(tenant_id=TENANT, app_id=APP, node_id="node-a")

    assert _service(sqlite_session).delete_binding(APP) is True
    assert sqlite_session.get(AgentAppNodeBinding, APP) is None
    assert _service(sqlite_session).delete_binding(APP) is False

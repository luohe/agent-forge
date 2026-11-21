"""Tests for the logical-node management service (agent-node-logical-binding B2).

Mirrors the registration-service test style: in-memory SQLite with the nodes,
agent_app_instances and agent_app_node_bindings tables, no Redis (or a stub
index) — the session is caller-owned, services only mutate it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from models.agent_app_instance import (
    AgentAppInstance,
    AgentAppNodeBinding,
    AppInstanceStatus,
    Node,
    NodeStatus,
    ServiceState,
)
from services.agent_node_management_service import (
    BindingConflictError,
    NodeIdConflictError,
    NodeNotBoundError,
    NodeNotFoundError,
    NodeOwnsAppBindingsError,
    NodeStillBoundError,
    bind_node,
    create_node,
    delete_node,
    list_nodes,
    set_node_deployment_enabled,
    set_node_offline,
    set_node_online,
    unbind_node,
    update_node,
)


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Node.__table__.create(engine)
    AgentAppInstance.__table__.create(engine)
    AgentAppNodeBinding.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


class _StubIndex:
    """NodeInstanceIndex stub: fixed members, records discards."""

    def __init__(self, members: set[str] | None = None) -> None:
        self._members = members if members is not None else set()
        self.discarded: dict[str, list[str]] = {}

    def members(self, node_id: str) -> set[str]:
        return set(self._members)

    def discard_many(self, node_id: str, instance_ids: list[str]) -> None:
        self.discarded[node_id] = list(instance_ids)


def _add_instance(sf, *, instance_id, node_id, status) -> None:
    with sf() as session:
        session.add(
            AgentAppInstance(
                id=instance_id,
                app_id=f"app-{instance_id}",
                tenant_id="tenant-a",
                node_id=node_id,
                status=status,
                generation=0,
                local_data_path=f"/data/{instance_id}",
            )
        )
        session.commit()


def _add_binding(sf, *, app_id, node_id) -> None:
    with sf() as session:
        session.add(AgentAppNodeBinding(app_id=app_id, tenant_id="tenant-a", node_id=node_id))
        session.commit()


def _add_live_app(sf, *, app_id, name, node_id, archived: bool = False) -> None:
    """Create a real App + roster Agent (ACTIVE by default) + a binding to node_id.

    Mirrors the production shape a binding points at; ``archived=True`` marks the
    backing agent ARCHIVED (decommissioned) to exercise the ghost-filtering path.
    """
    from models.agent import Agent, AgentScope, AgentSource, AgentStatus
    from models.model import App

    with sf() as session:
        App.__table__.create(session.get_bind(), checkfirst=True)
        Agent.__table__.create(session.get_bind(), checkfirst=True)
        session.add(App(id=app_id, tenant_id="tenant-a", name=name, mode="agent", enable_site=False, enable_api=False))
        session.add(
            Agent(
                tenant_id="tenant-a",
                name=name,
                scope=AgentScope.ROSTER,
                source=AgentSource.AGENT_APP,
                app_id=app_id,
                status=AgentStatus.ARCHIVED if archived else AgentStatus.ACTIVE,
            )
        )
        session.add(AgentAppNodeBinding(app_id=app_id, tenant_id="tenant-a", node_id=node_id))
        session.commit()


def _get_node(sf, node_id) -> Node | None:
    with sf() as session:
        return session.get(Node, node_id)


def test_create_node_inserts_offline_unbound_row() -> None:
    sf = _session_factory()
    with sf() as session:
        node = create_node(session, node_id="node-a", display_name="生产机-A", allowed_tenants="t1,t2", max_apps=10)
        session.commit()

    assert node.node_id == "node-a"
    stored = _get_node(sf, "node-a")
    assert stored is not None
    assert stored.status == NodeStatus.OFFLINE
    assert stored.physical_node_id is None
    assert stored.internal_url is None
    assert stored.service_state == ServiceState.SERVING
    assert stored.deployment_enabled is True
    assert stored.display_name == "生产机-A"
    assert stored.allowed_tenants == "t1,t2"
    assert stored.max_apps == 10


def test_create_node_conflicts_on_existing_id() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
        with pytest.raises(NodeIdConflictError):
            create_node(session, node_id="node-a")


def test_update_node_changes_config_but_never_node_id() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a", display_name="old", allowed_tenants="", max_apps=5)
        session.commit()
    with sf() as session:
        update_node(session, node_id="node-a", display_name="new", allowed_tenants="t1", max_apps=None)
        session.commit()

    node = _get_node(sf, "node-a")
    assert node is not None
    assert node.node_id == "node-a"
    assert node.display_name == "new"
    assert node.allowed_tenants == "t1"
    assert node.max_apps is None


def test_update_node_missing_raises_not_found() -> None:
    sf = _session_factory()
    with sf() as session:
        with pytest.raises(NodeNotFoundError):
            update_node(session, node_id="ghost", display_name="x", allowed_tenants="", max_apps=1)


def test_bind_node_attaches_physical_and_sweeps_via_db_scan() -> None:
    sf = _session_factory()
    _add_instance(sf, instance_id="inst-1", node_id="node-a", status=AppInstanceStatus.READY)
    _add_instance(sf, instance_id="inst-2", node_id="node-b", status=AppInstanceStatus.RUNNING)
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
    with sf() as session:
        node = bind_node(
            session,
            logical_node_id="node-a",
            physical_node_id="p-10-0-0-11",
            internal_url="http://10.0.0.11:8100",
            index=None,  # no index → DB-scan sweep path
        )
        session.commit()

    assert node.physical_node_id == "p-10-0-0-11"
    stored = _get_node(sf, "node-a")
    assert stored is not None
    assert stored.status == NodeStatus.ONLINE
    assert stored.service_state == ServiceState.SERVING
    assert stored.internal_url == "http://10.0.0.11:8100"
    assert stored.last_seen is not None

    with sf() as session:
        swept = session.get(AgentAppInstance, "inst-1")
        untouched = session.get(AgentAppInstance, "inst-2")
    assert swept is not None
    assert swept.status == AppInstanceStatus.UNAVAILABLE
    assert untouched is not None
    assert untouched.status == AppInstanceStatus.RUNNING


def test_bind_node_sweeps_through_reverse_index_members() -> None:
    sf = _session_factory()
    _add_instance(sf, instance_id="inst-1", node_id="node-a", status=AppInstanceStatus.RUNNING)
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
    index = _StubIndex({"inst-1"})
    with sf() as session:
        bind_node(
            session,
            logical_node_id="node-a",
            physical_node_id="p-x",
            internal_url="http://10.0.0.9:8100",
            index=index,
        )
        session.commit()

    with sf() as session:
        swept = session.get(AgentAppInstance, "inst-1")
    assert swept is not None
    assert swept.status == AppInstanceStatus.UNAVAILABLE
    assert index.discarded.get("node-a") == ["inst-1"]


def test_bind_node_missing_logical_node() -> None:
    sf = _session_factory()
    with sf() as session:
        with pytest.raises(NodeNotFoundError):
            bind_node(session, logical_node_id="ghost", physical_node_id="p-x", internal_url="http://x:1")


def test_bind_node_conflicts_when_logical_already_bound() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        with pytest.raises(BindingConflictError):
            bind_node(session, logical_node_id="node-a", physical_node_id="p-2", internal_url="http://2:2")


def test_bind_node_conflicts_when_physical_used_by_other_logical() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        create_node(session, node_id="node-b")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        with pytest.raises(BindingConflictError):
            bind_node(session, logical_node_id="node-b", physical_node_id="p-1", internal_url="http://2:2")


def test_bind_node_rejects_when_physical_is_wiping(monkeypatch) -> None:
    """物理节点正在清空应用内容时禁止绑定到逻辑节点（409 node_wiping 语义）。"""
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from services.agent_node_management_service import NodeWipingError

    monkeypatch.setattr(
        RedisRuntimeState, "get_node_wipe_status_sync", lambda self, node_id: {"removed_dirs": 0, "total_dirs": 2}
    )
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        with pytest.raises(NodeWipingError):
            bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")


def test_unbind_node_clears_attachment_and_sweeps_but_keeps_switches() -> None:
    sf = _session_factory()
    _add_instance(sf, instance_id="inst-1", node_id="node-a", status=AppInstanceStatus.STOPPED)
    with sf() as session:
        create_node(session, node_id="node-a")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        set_node_deployment_enabled(session, logical_node_id="node-a", enabled=False)
        set_node_offline(session, logical_node_id="node-a")
        session.commit()
    # Re-mark live so the unbind sweep has something to do (offline already swept).
    with sf() as session:
        instance = session.get(AgentAppInstance, "inst-1")
        assert instance is not None
        instance.status = AppInstanceStatus.RUNNING
        session.commit()

    with sf() as session:
        node = unbind_node(session, logical_node_id="node-a")
        session.commit()

    assert node.physical_node_id is None
    stored = _get_node(sf, "node-a")
    assert stored is not None
    assert stored.internal_url is None
    assert stored.status == NodeStatus.OFFLINE
    # switches survive an unbind (re-bind makes them effective again)
    assert stored.deployment_enabled is False
    assert stored.service_state == ServiceState.OFFLINE
    with sf() as session:
        swept = session.get(AgentAppInstance, "inst-1")
    assert swept is not None
    assert swept.status == AppInstanceStatus.UNAVAILABLE


def test_unbind_node_when_not_bound_raises() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
        with pytest.raises(NodeNotBoundError):
            unbind_node(session, logical_node_id="node-a")


def test_unbind_missing_node_raises_not_found() -> None:
    sf = _session_factory()
    with sf() as session:
        with pytest.raises(NodeNotFoundError):
            unbind_node(session, logical_node_id="ghost")


def test_offline_and_online_only_touch_service_state() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        session.commit()

    with sf() as session:
        node = set_node_offline(session, logical_node_id="node-a")
        session.commit()
    assert node.service_state == ServiceState.OFFLINE
    stored = _get_node(sf, "node-a")
    assert stored is not None
    # offline never touches binding / deployment_enabled / status
    assert stored.physical_node_id == "p-1"
    assert stored.internal_url == "http://1:1"
    assert stored.status == NodeStatus.ONLINE
    assert stored.deployment_enabled is True

    with sf() as session:
        node = set_node_online(session, logical_node_id="node-a")
        session.commit()
    assert node.service_state == ServiceState.SERVING


def test_offline_sweeps_instances() -> None:
    sf = _session_factory()
    _add_instance(sf, instance_id="inst-1", node_id="node-a", status=AppInstanceStatus.RUNNING)
    with sf() as session:
        create_node(session, node_id="node-a")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        session.commit()
    # bind swept it; revive to verify offline sweeps again
    with sf() as session:
        instance = session.get(AgentAppInstance, "inst-1")
        assert instance is not None
        instance.status = AppInstanceStatus.READY
        session.commit()
    with sf() as session:
        set_node_offline(session, logical_node_id="node-a")
        session.commit()
    with sf() as session:
        swept = session.get(AgentAppInstance, "inst-1")
    assert swept is not None
    assert swept.status == AppInstanceStatus.UNAVAILABLE


def test_offline_stop_runs_before_sweep_uses_index(monkeypatch) -> None:
    """停容器先于标 UNAVAILABLE, 否则标完就查不到 RUNNING/READY 来停了 （停序原顺序的 bug)."""
    import services.agent_node_management_service as mgmt

    order: list[str] = []
    monkeypatch.setattr(mgmt, "_push_self_config_best_effort", lambda node: None)
    monkeypatch.setattr(
        mgmt, "_invalidate_stale_instances", lambda session, *, node_id, index=None: order.append("sweep") or 0
    )
    monkeypatch.setattr(
        mgmt, "_stop_live_containers_best_effort", lambda *, node, session: order.append("stop")
    )
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        session.commit()
    # bind 自己也走这两个 mocked 调用, 清掉后只测 offline 后的顺序。
    order.clear()
    with sf() as session:
        set_node_offline(session, logical_node_id="node-a")
    assert order == ["stop", "sweep"]


def test_offline_online_require_bound_node() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
        with pytest.raises(NodeNotBoundError):
            set_node_offline(session, logical_node_id="node-a")
        with pytest.raises(NodeNotBoundError):
            set_node_online(session, logical_node_id="node-a")


def test_deployment_switch_sets_flag_and_needs_bound_node() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        session.commit()
        with pytest.raises(NodeNotBoundError):
            set_node_deployment_enabled(session, logical_node_id="node-a", enabled=False)
    with sf() as session:
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        node = set_node_deployment_enabled(session, logical_node_id="node-a", enabled=False)
        session.commit()
    assert node.deployment_enabled is False
    stored = _get_node(sf, "node-a")
    assert stored is not None
    assert stored.deployment_enabled is False
    assert stored.service_state == ServiceState.SERVING  # switch does not touch service_state


def test_delete_node_requires_unbound_and_no_live_app_bindings() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-a")
        create_node(session, node_id="node-b")
        create_node(session, node_id="node-c")
        create_node(session, node_id="node-d")
        bind_node(session, logical_node_id="node-a", physical_node_id="p-1", internal_url="http://1:1")
        session.commit()
    _add_live_app(sf, app_id="app-live", name="在线应用", node_id="node-b")
    _add_binding(sf, app_id="app-ghost", node_id="node-c")  # app 已不存在的残留 binding
    _add_live_app(sf, app_id="app-archived", name="已归档", node_id="node-d", archived=True)

    with sf() as session:
        with pytest.raises(NodeStillBoundError):
            delete_node(session, node_id="node-a")  # still physically bound
        with pytest.raises(NodeOwnsAppBindingsError):
            delete_node(session, node_id="node-b")  # 名下仍有活应用

        delete_node(session, node_id="node-c")  # 残留 binding 不拦
        delete_node(session, node_id="node-d")  # 归档 agent 不拦
        session.commit()
    assert _get_node(sf, "node-c") is None
    assert _get_node(sf, "node-d") is None
    assert _get_node(sf, "node-b") is not None  # 仍被拦，未删


def test_delete_missing_node_raises_not_found() -> None:
    sf = _session_factory()
    with sf() as session:
        with pytest.raises(NodeNotFoundError):
            delete_node(session, node_id="ghost")


def test_list_nodes_returns_all_in_creation_order() -> None:
    sf = _session_factory()
    with sf() as session:
        create_node(session, node_id="node-b")
        create_node(session, node_id="node-a")
        session.commit()
    with sf() as session:
        nodes = list_nodes(session)
    assert [n.node_id for n in nodes] == ["node-b", "node-a"]


def test_list_node_apps_returns_only_live_app_ids_with_names() -> None:
    sf = _session_factory()
    _add_live_app(sf, app_id="app-1", name="客服助手", node_id="node-a")
    _add_live_app(sf, app_id="app-2", name="数据报表", node_id="node-a")
    _add_binding(sf, app_id="app-3", node_id="node-a")  # 无 app 的残留 binding
    _add_live_app(sf, app_id="app-4", name="已归档", node_id="node-a", archived=True)

    from services.agent_node_management_service import list_node_apps

    with sf() as session:
        apps = list_node_apps(session, node_id="node-a")
    assert apps == [{"app_id": "app-1", "name": "客服助手"}, {"app_id": "app-2", "name": "数据报表"}]

    with sf() as session:
        assert list_node_apps(session, node_id="ghost") == []

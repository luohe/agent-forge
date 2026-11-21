"""Tests for the logical-node management console surface (agent-node-logical-binding).

Mirrors ``test_agent_nodes_internal.py``: Flask ``test_request_context`` plus
``unwrap()`` on the wrapped view, service layer fully stubbed. The login/admin
decorator chain is exercised only for ``workspace_owner_required`` (the owner-only
gate introduced for this surface); the shared wraps decorators belong to
``controllers/console/wraps.py``. These tests cover payload validation, service
wiring, error-code mapping, and the owner gate.
"""

from __future__ import annotations

from contextlib import contextmanager
from inspect import unwrap
from unittest.mock import Mock

import pytest
from flask import Flask
from werkzeug.exceptions import Forbidden

from controllers.console.agent import node_management as mgmt
from controllers.console.agent.error import (
    BindingConflictHTTPError,
    InvalidNodeRequestHTTPError,
    NodeIdConflictHTTPError,
    NodeMgmtNotFoundHTTPError,
    NodeNotBoundHTTPError,
    NodeOwnsAppBindingsHTTPError,
    NodeStillBoundHTTPError,
    PhysicalNodeUnavailableHTTPError,
)
from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from models.agent_app_instance import Node, NodeStatus, ServiceState
from services.agent_node_management_service import (
    BindingConflictError,
    NodeIdConflictError,
    NodeNotBoundError,
    NodeNotFoundError,
    NodeOwnsAppBindingsError,
    NodeStillBoundError,
)


class _StubRuntimeState:
    """RedisRuntimeState test double with configurable liveness/resources."""

    def __init__(self, alive: set[str] | None = None, resources: dict[str, NodeResource] | None = None) -> None:
        self.alive = alive or set()
        self.resources = resources or {}

    def heartbeat_alive_sync(self, node_id: str) -> bool:
        return node_id in self.alive

    def get_node_resource_sync(self, node_id: str) -> NodeResource | None:
        return self.resources.get(node_id)

    def get_online_nodes_sync(self) -> list[NodeResource]:
        return [resource for resource in self.resources.values() if resource.node_id in self.alive]


@pytest.fixture
def fake_session(monkeypatch) -> Mock:
    session = Mock()
    session.scalar.return_value = 0  # default app_count for view building
    # _app_count 现经 count_live_node_apps → _node_binding_app_ids → session.scalars(...);
    # 空返回让 _live_app_ids 短路、count 落 0（无 monkeypatch 的视图测试走这条路）。
    session.scalars.return_value = []

    @contextmanager
    def fake_create_session():
        yield session

    monkeypatch.setattr(
        "controllers.console.agent.node_management.session_factory.create_session",
        Mock(side_effect=fake_create_session),
    )
    return session


@pytest.fixture
def stub_runtime(monkeypatch) -> _StubRuntimeState:
    runtime = _StubRuntimeState()
    monkeypatch.setattr(
        "controllers.console.agent.node_management.RedisRuntimeState",
        lambda redis_client: runtime,
    )
    return runtime


def _node(
    node_id: str,
    *,
    display_name: str | None = None,
    physical_node_id: str | None = None,
    internal_url: str | None = None,
    status: NodeStatus = NodeStatus.OFFLINE,
    service_state: ServiceState = ServiceState.SERVING,
    deployment_enabled: bool = True,
) -> Node:
    node = Node(node_id=node_id, allowed_tenants="", status=status)
    node.display_name = display_name
    node.physical_node_id = physical_node_id
    node.internal_url = internal_url
    node.service_state = service_state
    node.deployment_enabled = deployment_enabled
    return node


# ─────────────── payload validators ───────────────


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"node_id": ""},
        {"node_id": "x" * 256},
        {"node_id": 42},
        {"node_id": "node-a", "display_name": 7},
        {"node_id": "node-a", "allowed_tenants": {"a": 1}},
        {"node_id": "node-a", "allowed_tenants": ["t1", 2]},
        {"node_id": "node-a", "max_apps": 0},
        {"node_id": "node-a", "max_apps": "5"},
    ],
)
def test_create_payload_rejects_invalid(payload) -> None:
    with pytest.raises(ValueError):
        mgmt.NodeCreatePayloadValidator.parse(payload)


def test_create_payload_normalizes() -> None:
    node_id, display_name, allowed_tenants, max_apps = mgmt.NodeCreatePayloadValidator.parse(
        {
            "node_id": " node-a ",
            "display_name": " 生产机-A ",
            "allowed_tenants": ["t1", " t2 ", "t1"],
            "max_apps": 9,
        }
    )
    assert (node_id, display_name, allowed_tenants, max_apps) == ("node-a", "生产机-A", "t1,t2", 9)


def test_create_payload_defaults() -> None:
    assert mgmt.NodeCreatePayloadValidator.parse({"node_id": "node-a"}) == ("node-a", None, "", None)


def test_update_payload_is_partial_and_rejects_node_id() -> None:
    fields = mgmt.NodeUpdatePayloadValidator.parse({"display_name": "新名字", "max_apps": None})
    assert fields == {"display_name": "新名字", "max_apps": None}

    with pytest.raises(ValueError):
        mgmt.NodeUpdatePayloadValidator.parse({"node_id": "other"})
    with pytest.raises(ValueError):
        mgmt.NodeUpdatePayloadValidator.parse({"display_name": 42})
    with pytest.raises(ValueError):
        mgmt.NodeUpdatePayloadValidator.parse("not-a-dict")


def test_bind_payload_requires_both_fields() -> None:
    assert mgmt.NodeBindPayloadValidator.parse({"physical_node_id": "p-1", "internal_url": "http://x:1"}) == (
        "p-1",
        "http://x:1",
    )
    for bad in (None, {}, {"physical_node_id": "p-1"}, {"physical_node_id": "p-1", "internal_url": ""}):
        with pytest.raises(ValueError):
            mgmt.NodeBindPayloadValidator.parse(bad)


# ─────────────── GET /agent-nodes/mgmt ───────────────


def _list_request(app: Flask):
    return app.test_request_context("/agent-nodes/mgmt", method="GET")


def test_mgmt_list_builds_full_views(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    monkeypatch.setattr(mgmt, "count_live_node_apps", Mock(return_value=3))
    stub_runtime.alive = {"node-a"}
    stub_runtime.resources = {
        "node-a": NodeResource(node_id="node-a", disk_free_pct=0.62, disk_free_gb=82.5, cpu_pct=0.4, mem_pct=0.5),
    }
    nodes = [
        _node(
            "node-a",
            display_name="生产机-A",
            physical_node_id="p-1",
            internal_url="http://10.0.0.11:8100",
            status=NodeStatus.ONLINE,
        ),
        _node("node-b", display_name=None),
    ]
    monkeypatch.setattr(mgmt, "list_nodes", Mock(return_value=nodes))

    api = mgmt.AgentNodeMgmtListApi()
    with _list_request(app):
        body, status = unwrap(api.get)(api, current_user=Mock())

    assert status == 200
    assert len(body["nodes"]) == 2
    bound, unbound = body["nodes"]
    assert bound["node_id"] == "node-a"
    assert bound["display_name"] == "生产机-A"
    assert bound["physical_node_id"] == "p-1"
    assert bound["internal_url"] == "http://10.0.0.11:8100"
    assert bound["status"] == "online"
    assert bound["service_state"] == "serving"
    assert bound["deployment_enabled"] is True
    assert bound["heartbeat_alive"] is True
    assert bound["disk_free_gb"] == 82.5
    assert bound["disk_free_pct"] == 0.62
    assert bound["app_count"] == 3

    # unbound: display_name falls back to node_id, no watermarks
    assert unbound["display_name"] == "node-b"
    assert unbound["physical_node_id"] is None
    assert unbound["heartbeat_alive"] is False
    assert unbound["disk_free_gb"] is None
    assert unbound["disk_free_pct"] is None


def test_mgmt_list_degrades_when_redis_resource_unreadable(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    monkeypatch.setattr(mgmt, "list_nodes", Mock(return_value=[_node("node-a", status=NodeStatus.ONLINE)]))
    api = mgmt.AgentNodeMgmtListApi()
    with _list_request(app):
        body, status = unwrap(api.get)(api, current_user=Mock())

    assert status == 200
    assert body["nodes"][0]["heartbeat_alive"] is False
    assert body["nodes"][0]["disk_free_gb"] is None


# ─────────────── GET /agent-nodes/mgmt/physical ───────────────


def test_physical_pool_excludes_logical_and_bound_physical_ids(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    stub_runtime.alive = {"p-bound", "p-is-logical", "p-free"}
    resources = {
        "p-bound": NodeResource(node_id="p-bound", disk_free_pct=0.8, internal_url="http://10.0.0.1:8100"),
        "p-is-logical": NodeResource(node_id="p-is-logical", disk_free_pct=0.7, internal_url="http://10.0.0.2:8100"),
        "p-free": NodeResource(node_id="p-free", disk_free_pct=0.9, internal_url="http://10.0.0.3:8100"),
        "p-dead": NodeResource(node_id="p-dead", disk_free_pct=0.1, internal_url="http://10.0.0.4:8100"),
    }
    stub_runtime.resources = resources
    nodes = [
        _node("p-is-logical", status=NodeStatus.OFFLINE),  # logical id happens to be a member
        _node("node-a", physical_node_id="p-bound", status=NodeStatus.ONLINE),
    ]
    monkeypatch.setattr(mgmt, "list_nodes", Mock(return_value=nodes))

    api = mgmt.AgentNodeMgmtPhysicalApi()
    with app.test_request_context("/agent-nodes/mgmt/physical", method="GET"):
        body, status = unwrap(api.get)(api, current_user=Mock())

    assert status == 200
    assert [item["physical_node_id"] for item in body["physical_nodes"]] == ["p-free"]
    free = body["physical_nodes"][0]
    assert free["internal_url"] == "http://10.0.0.3:8100"
    assert free["heartbeat_alive"] is True
    assert free["disk_free_gb"] == resources["p-free"].disk_free_gb
    assert "deployment_enabled" not in free
    assert "allowed_tenants" not in free


# ─────────────── POST /agent-nodes/mgmt (create) ───────────────


def _create_request(app: Flask, payload):
    return app.test_request_context("/agent-nodes/mgmt", method="POST", json=payload)


def test_create_returns_201_view(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    created = _node("node-a", display_name="生产机-A")
    service = Mock(return_value=created)
    monkeypatch.setattr(mgmt, "create_node", service)

    api = mgmt.AgentNodeMgmtListApi()
    with _create_request(app, {"node_id": "node-a", "display_name": "生产机-A", "max_apps": 5}):
        body, status = unwrap(api.post)(api, current_user=Mock())

    assert status == 201
    assert body["node_id"] == "node-a"
    assert body["display_name"] == "生产机-A"
    assert body["heartbeat_alive"] is False
    assert service.call_args.kwargs == {
        "node_id": "node-a",
        "display_name": "生产机-A",
        "allowed_tenants": "",
        "max_apps": 5,
    }
    fake_session.commit.assert_called_once()


def test_create_conflict_maps_409(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    monkeypatch.setattr(mgmt, "create_node", Mock(side_effect=NodeIdConflictError("node-a")))
    api = mgmt.AgentNodeMgmtListApi()
    with _create_request(app, {"node_id": "node-a"}):
        with pytest.raises(NodeIdConflictHTTPError):
            unwrap(api.post)(api, current_user=Mock())


def test_create_invalid_payload_raises_400(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState) -> None:
    api = mgmt.AgentNodeMgmtListApi()
    with _create_request(app, {}):
        with pytest.raises(InvalidNodeRequestHTTPError):
            unwrap(api.post)(api, current_user=Mock())


# ─────────────── PATCH / DELETE /apps ───────────────


def _node_request(app: Flask, node_id: str, method: str, payload=None, suffix: str = ""):
    return app.test_request_context(f"/agent-nodes/mgmt/{node_id}{suffix}", method=method, json=payload)


def test_patch_updates_only_provided_fields(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    updated = _node("node-a", display_name="新名字", status=NodeStatus.ONLINE)
    service = Mock(return_value=updated)
    monkeypatch.setattr(mgmt, "update_node", service)

    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "node-a", "PATCH", {"display_name": "新名字"}):
        body, status = unwrap(api.patch)(api, "node-a", current_user=Mock())

    assert status == 200
    assert body["display_name"] == "新名字"
    assert service.call_args.kwargs == {"node_id": "node-a", "display_name": "新名字"}


def test_patch_missing_node_maps_404(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    monkeypatch.setattr(mgmt, "update_node", Mock(side_effect=NodeNotFoundError("ghost")))
    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "ghost", "PATCH", {"display_name": "x"}):
        with pytest.raises(NodeMgmtNotFoundHTTPError):
            unwrap(api.patch)(api, "ghost", current_user=Mock())


def test_delete_returns_204(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    service = Mock()
    monkeypatch.setattr(mgmt, "delete_node", service)
    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "node-a", "DELETE"):
        body, status = unwrap(api.delete)(api, "node-a", current_user=Mock())

    assert status == 204
    service.assert_called_once()
    assert service.call_args.kwargs == {"node_id": "node-a"}
    fake_session.commit.assert_called_once()


def test_delete_still_bound_maps_409(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    monkeypatch.setattr(mgmt, "delete_node", Mock(side_effect=NodeStillBoundError("node-a")))
    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "node-a", "DELETE"):
        with pytest.raises(NodeStillBoundHTTPError):
            unwrap(api.delete)(api, "node-a", current_user=Mock())


def test_delete_owns_app_bindings_maps_409(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    monkeypatch.setattr(mgmt, "delete_node", Mock(side_effect=NodeOwnsAppBindingsError("node-a")))
    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "node-a", "DELETE"):
        with pytest.raises(NodeOwnsAppBindingsHTTPError):
            unwrap(api.delete)(api, current_user=Mock(), node_id="node-a")


def test_delete_missing_maps_404(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    monkeypatch.setattr(mgmt, "delete_node", Mock(side_effect=NodeNotFoundError("ghost")))
    api = mgmt.AgentNodeMgmtApi()
    with _node_request(app, "ghost", "DELETE"):
        with pytest.raises(NodeMgmtNotFoundHTTPError):
            unwrap(api.delete)(api, "ghost", current_user=Mock())


def test_node_apps_list(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    service = Mock(return_value=[{"app_id": "app-1", "name": "客服助手"}])
    monkeypatch.setattr(mgmt, "list_node_apps", service)
    api = mgmt.AgentNodeMgmtAppsApi()
    with _node_request(app, "node-a", "GET", suffix="/apps"):
        body, status = unwrap(api.get)(api, "node-a", current_user=Mock())

    assert status == 200
    assert body["apps"] == [{"app_id": "app-1", "name": "客服助手"}]
    assert service.call_args.kwargs == {"node_id": "node-a"}


# ─────────────── bind / unbind / switches ───────────────


def test_bind_rejects_dead_physical(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    service = Mock()
    monkeypatch.setattr(mgmt, "bind_node", service)
    stub_runtime.alive = set()  # no heartbeat

    api = mgmt.AgentNodeMgmtBindApi()
    payload = {"physical_node_id": "p-1", "internal_url": "http://x:1"}
    with _node_request(app, "node-a", "POST", payload, suffix="/bind"):
        with pytest.raises(PhysicalNodeUnavailableHTTPError):
            unwrap(api.post)(api, "node-a", current_user=Mock())
    service.assert_not_called()


def test_bind_success_returns_view(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    stub_runtime.alive = {"p-1", "node-a"}
    bound = _node("node-a", physical_node_id="p-1", internal_url="http://10.0.0.11:8100", status=NodeStatus.ONLINE)
    service = Mock(return_value=bound)
    monkeypatch.setattr(mgmt, "bind_node", service)

    api = mgmt.AgentNodeMgmtBindApi()
    payload = {"physical_node_id": "p-1", "internal_url": "http://10.0.0.11:8100"}
    with _node_request(app, "node-a", "POST", payload, suffix="/bind"):
        body, status = unwrap(api.post)(api, "node-a", current_user=Mock())

    assert status == 200
    assert body["physical_node_id"] == "p-1"
    assert body["status"] == "online"
    kwargs = service.call_args.kwargs
    assert kwargs["logical_node_id"] == "node-a"
    assert kwargs["physical_node_id"] == "p-1"
    assert kwargs["internal_url"] == "http://10.0.0.11:8100"
    assert kwargs["index"] is not None  # ADR-3 reverse index drives the bind sweep


def test_bind_conflict_maps_409(app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch) -> None:
    stub_runtime.alive = {"p-1"}
    monkeypatch.setattr(mgmt, "bind_node", Mock(side_effect=BindingConflictError("taken")))
    api = mgmt.AgentNodeMgmtBindApi()
    payload = {"physical_node_id": "p-1", "internal_url": "http://x:1"}
    with _node_request(app, "node-a", "POST", payload, suffix="/bind"):
        with pytest.raises(BindingConflictHTTPError):
            unwrap(api.post)(api, "node-a", current_user=Mock())


def test_unbind_success_and_not_bound_error(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    service = Mock(return_value=_node("node-a"))
    monkeypatch.setattr(mgmt, "unbind_node", service)
    api = mgmt.AgentNodeMgmtUnbindApi()
    with _node_request(app, "node-a", "POST", suffix="/unbind"):
        body, status = unwrap(api.post)(api, "node-a", current_user=Mock())
    assert status == 200
    assert body["physical_node_id"] is None
    assert body["status"] == "offline"
    assert service.call_args.kwargs["logical_node_id"] == "node-a"

    service.side_effect = NodeNotBoundError("node-a")
    with _node_request(app, "node-a", "POST", suffix="/unbind"):
        with pytest.raises(NodeNotBoundHTTPError):
            unwrap(api.post)(api, "node-a", current_user=Mock())


@pytest.mark.parametrize(
    ("resource_cls", "suffix", "service_name", "service_kwargs", "field", "value"),
    [
        ("AgentNodeMgmtOfflineApi", "/offline", "set_node_offline", {}, "service_state", "offline"),
        ("AgentNodeMgmtOnlineApi", "/online", "set_node_online", {}, "service_state", "serving"),
        (
            "AgentNodeMgmtDeploymentOffApi",
            "/deployment-off",
            "set_node_deployment_enabled",
            {"enabled": False},
            "deployment_enabled",
            False,
        ),
        (
            "AgentNodeMgmtDeploymentOnApi",
            "/deployment-on",
            "set_node_deployment_enabled",
            {"enabled": True},
            "deployment_enabled",
            True,
        ),
    ],
)
def test_switch_actions(
    app: Flask,
    fake_session: Mock,
    stub_runtime: _StubRuntimeState,
    monkeypatch,
    resource_cls,
    suffix,
    service_name,
    service_kwargs,
    field,
    value,
) -> None:
    node = _node("node-a", physical_node_id="p-1", status=NodeStatus.ONLINE)
    if field == "service_state" and value == "offline":
        node.service_state = ServiceState.OFFLINE
    else:
        node.service_state = ServiceState.SERVING
    if field == "deployment_enabled":
        node.deployment_enabled = bool(value)
    service = Mock(return_value=node)
    monkeypatch.setattr(mgmt, service_name, service)

    api = getattr(mgmt, resource_cls)()
    with _node_request(app, "node-a", "POST", suffix=suffix):
        body, status = unwrap(api.post)(api, "node-a", current_user=Mock())

    assert status == 200
    assert body[field] == value
    kwargs = service.call_args.kwargs
    assert kwargs["logical_node_id"] == "node-a"
    for key, expected in service_kwargs.items():
        assert kwargs[key] == expected


@pytest.mark.parametrize("suffix", ["/offline", "/online", "/deployment-off", "/deployment-on"])
def test_switch_actions_require_bound_node(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch, suffix
) -> None:
    monkeypatch.setattr(mgmt, "set_node_offline", Mock(side_effect=NodeNotBoundError("node-a")))
    monkeypatch.setattr(mgmt, "set_node_online", Mock(side_effect=NodeNotBoundError("node-a")))
    monkeypatch.setattr(mgmt, "set_node_deployment_enabled", Mock(side_effect=NodeNotBoundError("node-a")))
    resource = {
        "/offline": mgmt.AgentNodeMgmtOfflineApi,
        "/online": mgmt.AgentNodeMgmtOnlineApi,
        "/deployment-off": mgmt.AgentNodeMgmtDeploymentOffApi,
        "/deployment-on": mgmt.AgentNodeMgmtDeploymentOnApi,
    }[suffix]()
    with _node_request(app, "node-a", "POST", suffix=suffix):
        with pytest.raises(NodeNotBoundHTTPError):
            unwrap(resource.post)(resource, "node-a", current_user=Mock())


# ─────────────── review follow-ups ───────────────


def test_workspace_owner_required_allows_owner_only(monkeypatch) -> None:
    from models import Account
    from models.account import TenantAccountRole

    class _ProxyStub:
        def __init__(self, user):
            self._user = user

        def _get_current_object(self):
            return self._user

    ran = []

    @mgmt.workspace_owner_required
    def view():
        ran.append(True)
        return "ok"

    owner = Account(name="Admin", email="admin@example.com")
    owner.role = TenantAccountRole.OWNER
    monkeypatch.setattr("libs.login.current_user", _ProxyStub(owner))
    assert view() == "ok"
    assert ran == [True]

    admin = Account(name="Admin", email="admin@example.com")
    admin.role = TenantAccountRole.ADMIN
    monkeypatch.setattr("libs.login.current_user", _ProxyStub(admin))
    with pytest.raises(Forbidden):
        view()


def test_mgmt_list_bound_node_falls_back_to_physical_heartbeat(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    # Post-bind / pre-config-pull window: the physical still heartbeats under its
    # physical id while the logical key is not yet populated (~30s config-pull).
    stub_runtime.alive = {"p-1"}
    stub_runtime.resources = {
        "p-1": NodeResource(node_id="p-1", disk_free_pct=0.3, disk_free_gb=10.0, internal_url="http://10.0.0.11:8100"),
    }
    node = _node("node-a", physical_node_id="p-1", internal_url="http://10.0.0.11:8100", status=NodeStatus.ONLINE)
    monkeypatch.setattr(mgmt, "list_nodes", Mock(return_value=[node]))

    api = mgmt.AgentNodeMgmtListApi()
    with _list_request(app):
        body, status = unwrap(api.get)(api, current_user=Mock())

    assert status == 200
    view = body["nodes"][0]
    assert view["heartbeat_alive"] is True
    assert view["disk_free_gb"] == 10.0
    assert view["disk_free_pct"] == 0.3


def test_bind_unique_index_race_maps_409(
    app: Flask, fake_session: Mock, stub_runtime: _StubRuntimeState, monkeypatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    stub_runtime.alive = {"p-1"}
    monkeypatch.setattr(mgmt, "bind_node", Mock(return_value=_node("node-a", physical_node_id="p-1")))
    fake_session.commit.side_effect = IntegrityError("duplicate", params={}, orig=None)

    api = mgmt.AgentNodeMgmtBindApi()
    payload = {"physical_node_id": "p-1", "internal_url": "http://x:1"}
    with _node_request(app, "node-a", "POST", payload, suffix="/bind"):
        with pytest.raises(BindingConflictHTTPError):
            unwrap(api.post)(api, "node-a", current_user=Mock())
    fake_session.rollback.assert_called_once()

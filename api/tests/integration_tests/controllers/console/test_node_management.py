"""E1 integration tests: logical-node management surface (agent-node-logical-binding).

Covers the console 管理面 contract (「接口与数据契约」§5/§6) end to end with a real
Flask test client + MySQL + Redis — no service unwrapping or stubbing:

- owner-only gate (403 for non-OWNER accounts, AC-9)
- logical node CRUD + payload validation errors
- list views (LogicalNodeView / PhysicalNodeView exact shapes)
- bind/unbind/offline/online/deployment-off/deployment-on actions
- node apps listing (换机辅助)

Self-contained bootstrap: ``tests/integration_tests/conftest.py`` is currently not
importable in this branch (``_SIO_APP, _CACHED_APP = create_app()`` predates
``create_app() -> DifyApp``), so this module brings up its own app/config and
must be run with ``--noconftest``. It also never touches ``RegisterService.setup``
(a preexisting ``dify_setups`` row makes that call fail and its rollback path is
table-wide), and its teardown deletes only the rows it created — the suite can
run against a shared dev database.

A "live real node" is simulated by writing the same Redis keys the node agent
writes (heartbeat / resource snapshot / membership set), mirroring
``core.agent_sdk.adapters.redis_runtime_state``.
"""

from __future__ import annotations

import os
import pathlib
from collections.abc import Generator
from typing import Any
from uuid import uuid4

import pytest
from flask import Flask
from flask.testing import FlaskClient
from sqlalchemy import delete, select

# ─────────────── bootstrap (before any app/config import) ───────────────

_TESTS_DIR = pathlib.Path(__file__).resolve().parents[2]  # .../tests/integration_tests

os.environ.setdefault("STORAGE_TYPE", "opendal")
os.environ.setdefault("OPENDAL_SCHEME", "fs")
os.environ.setdefault("OPENDAL_FS_ROOT", "/tmp/dify-storage")
pathlib.Path(os.environ["OPENDAL_FS_ROOT"]).mkdir(parents=True, exist_ok=True)

_ENV_LOADED = False
for _candidate in (os.environ.get("DIFY_TEST_ENV_FILE"), str(_TESTS_DIR / ".env")):
    if _candidate and pathlib.Path(_candidate).exists():
        from dotenv import load_dotenv

        load_dotenv(_candidate, override=True)
        _ENV_LOADED = True
        break
if not _ENV_LOADED:
    raise RuntimeError("No integration test env file found; set DIFY_TEST_ENV_FILE to a configured .env.")

from app_factory import create_app

_CACHED_APP: Flask = create_app()

from constants import COOKIE_NAME_CSRF_TOKEN, HEADER_NAME_CSRF_TOKEN
from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name
from libs.datetime_utils import naive_utc_now
from libs.token import _real_cookie_name, generate_csrf_token
from models import Account, Tenant, TenantAccountJoin
from models.account import AccountStatus, TenantAccountRole
from models.agent_app_instance import AgentAppInstance, AgentAppNodeBinding, AppInstanceStatus, Node
from models.model import App
from services.account_service import AccountService

_MGMT_BASE = "/console/api"
_MGMT = "/console/api/agent-nodes/mgmt"
_PHYSICAL = "/console/api/agent-nodes/mgmt/physical"
_MEMBERS_KEY = "agent:node:members"

_LOGICAL_VIEW_KEYS = {
    "node_id",
    "display_name",
    "allowed_tenants",
    "max_apps",
    "deployment_enabled",
    "service_state",
    "status",
    "physical_node_id",
    "internal_url",
    "heartbeat_alive",
    "disk_free_gb",
    "disk_free_pct",
    "app_count",
}

_PHYSICAL_VIEW_KEYS = {
    "physical_node_id",
    "internal_url",
    "heartbeat_alive",
    "disk_free_gb",
    "disk_free_pct",
    "cpu_pct",
    "mem_pct",
}


# ─────────────── helpers ───────────────


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


class ConsoleCaller:
    """Per-account console requester over one shared Flask test client.

    The CSRF cookie lives in the client jar, so with two accounts in one test
    the jar would otherwise point at whichever logged in last — this wrappers
    re-stamps it before every request (JWT + ``X-CSRF-Token`` both match it).
    """

    def __init__(self, test_client: FlaskClient, account: Account) -> None:
        self._client = test_client
        self._jwt = AccountService.get_account_jwt_token(account)
        self._csrf = generate_csrf_token(account.id)
        self._cookie_name = _real_cookie_name(COOKIE_NAME_CSRF_TOKEN)

    def _headers(self) -> dict[str, str]:
        self._client.set_cookie(self._cookie_name, self._csrf)
        return {
            "Authorization": f"Bearer {self._jwt}",
            HEADER_NAME_CSRF_TOKEN: self._csrf,
        }

    def get(self, url: str, **kwargs: Any):
        return self._client.get(url, headers=self._headers(), **kwargs)

    def post(self, url: str, **kwargs: Any):
        return self._client.post(url, headers=self._headers(), **kwargs)

    def patch(self, url: str, **kwargs: Any):
        return self._client.patch(url, headers=self._headers(), **kwargs)

    def delete(self, url: str, **kwargs: Any):
        return self._client.delete(url, headers=self._headers(), **kwargs)


def _simulate_live_node_key(
    node_key: str, *, internal_url: str | None = None, disk_free_gb: float = 42.0
) -> NodeResource:
    """Write the same Redis keys a real node's 10s heartbeat writes."""
    resource = NodeResource(
        node_id=node_key,
        disk_free_pct=55.5,
        disk_free_gb=disk_free_gb,
        cpu_pct=12.5,
        mem_pct=33.3,
        active_apps=0,
        internal_url=internal_url,
    )
    redis_client.setex(serialize_redis_name(f"agent:node:heartbeat:{node_key}"), 30, "1")
    redis_client.setex(serialize_redis_name(f"agent:node:resource:{node_key}"), 30, resource.model_dump_json())
    redis_client.sadd(serialize_redis_name(_MEMBERS_KEY), node_key)
    return resource


def _assert_http_error(response, status_code: int, error_code: str) -> None:
    assert response.status_code == status_code, response.get_data(as_text=True)
    body = response.get_json()
    assert body is not None
    assert body["code"] == error_code


def _create_node(caller: ConsoleCaller, node_id: str, **extras) -> dict:
    response = caller.post(_MGMT, json={"node_id": node_id, **extras})
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def _bind_node(caller: ConsoleCaller, node_id: str, physical_id: str) -> dict:
    response = caller.post(
        f"{_MGMT}/{node_id}/bind",
        json={"physical_node_id": physical_id, "internal_url": f"http://{physical_id}:9000"},
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def _make_account(role: TenantAccountRole, *, prefix: str) -> tuple[Account, Tenant]:
    """Insert a fully usable console account + private tenant (no RegisterService)."""
    suffix = uuid4().hex[:8]
    with _CACHED_APP.app_context(), session_factory.create_session() as session:
        tenant = Tenant(name=f"{prefix}-{suffix}", status="normal")
        account = Account(email=f"{prefix}-{suffix}@example.com", name=f"{prefix}-{suffix}")
        account.status = AccountStatus.ACTIVE
        account.initialized_at = naive_utc_now()
        session.add_all([tenant, account])
        session.flush()
        session.add(TenantAccountJoin(tenant_id=tenant.id, account_id=account.id, role=role))
        session.commit()
        return account, tenant


def _drop_account(account: Account, tenant: Tenant) -> None:
    """Targeted cleanup of exactly the rows `_make_account` created."""
    with _CACHED_APP.app_context(), session_factory.create_session() as session:
        session.execute(delete(TenantAccountJoin).where(TenantAccountJoin.account_id == account.id))
        session.execute(delete(Account).where(Account.id == account.id))
        session.execute(delete(Tenant).where(Tenant.id == tenant.id))
        session.commit()


# ─────────────── fixtures ───────────────


@pytest.fixture(scope="module")
def flask_app() -> Flask:
    return _CACHED_APP


@pytest.fixture
def test_client(flask_app: Flask) -> Generator[FlaskClient, None, None]:
    with flask_app.test_client() as client:
        yield client


@pytest.fixture(scope="module")
def owner_account() -> Generator[Account, None, None]:
    account, tenant = _make_account(TenantAccountRole.OWNER, prefix="e1-owner")
    yield account
    _drop_account(account, tenant)


@pytest.fixture(scope="module")
def non_owner_account() -> Generator[Account, None, None]:
    account, tenant = _make_account(TenantAccountRole.NORMAL, prefix="e1-member")
    yield account
    _drop_account(account, tenant)


@pytest.fixture
def owner_caller(test_client: FlaskClient, owner_account) -> ConsoleCaller:
    return ConsoleCaller(test_client, owner_account)


@pytest.fixture
def non_owner_caller(test_client: FlaskClient, non_owner_account) -> ConsoleCaller:
    return ConsoleCaller(test_client, non_owner_account)


@pytest.fixture
def resource_pool() -> Generator[dict[str, list[str]], None, None]:
    """Rollback ledger: remove every row / Redis key this test created."""
    created: dict[str, list[str]] = {"nodes": [], "apps": [], "redis_ids": []}
    yield created
    with session_factory.create_session() as session:
        from models.agent import Agent

        if created["nodes"]:
            # Defensive: sweep any app bindings still pointing at test nodes
            # (a test aborting mid-flow could leave one behind).
            session.execute(delete(AgentAppNodeBinding).where(AgentAppNodeBinding.node_id.in_(created["nodes"])))
        if created["apps"]:
            session.execute(delete(AgentAppNodeBinding).where(AgentAppNodeBinding.app_id.in_(created["apps"])))
            # Live app fixtures also carry a backing roster Agent row (app_id = app.id).
            session.execute(delete(Agent).where(Agent.app_id.in_(created["apps"])))
        for app_id in created["apps"]:
            app = session.get(App, app_id)
            if app is not None:
                session.delete(app)
        if created["nodes"]:
            session.execute(delete(Node).where(Node.node_id.in_(created["nodes"])))
        session.commit()
    for rid in created["redis_ids"]:
        redis_client.delete(serialize_redis_name(f"agent:node:heartbeat:{rid}"))
        redis_client.delete(serialize_redis_name(f"agent:node:resource:{rid}"))
        redis_client.srem(serialize_redis_name(_MEMBERS_KEY), rid)


@pytest.fixture
def created_node(owner_caller: ConsoleCaller, resource_pool) -> dict:
    node_id = _unique_id("ln")
    resource_pool["nodes"].append(node_id)
    view = _create_node(owner_caller, node_id, display_name="Base Node")
    return {"node_id": node_id, "view": view}


@pytest.fixture
def bound_node(owner_caller: ConsoleCaller, resource_pool) -> dict:
    node_id = _unique_id("ln")
    physical_id = _unique_id("phys")
    resource_pool["nodes"].append(node_id)
    resource_pool["redis_ids"].append(physical_id)
    _create_node(owner_caller, node_id, display_name="Bound Node", max_apps=10)
    _simulate_live_node_key(physical_id, internal_url=f"http://{physical_id}:9000")
    view = _bind_node(owner_caller, node_id, physical_id)
    return {"node_id": node_id, "physical_id": physical_id, "view": view}


# ─────────────── permission gate (AC-9) ───────────────


class TestNodeMgmtPermissions:
    def test_list_nodes_rejects_non_owner(self, owner_caller, non_owner_caller):
        # The OWNER sanity-check: the same endpoint must answer 200 for the owner.
        assert owner_caller.get(_MGMT).status_code == 200
        response = non_owner_caller.get(_MGMT)
        assert response.status_code == 403

    def test_create_node_rejects_non_owner(self, non_owner_caller):
        node_id = _unique_id("ln")
        response = non_owner_caller.post(
            _MGMT,
            json={"node_id": node_id, "display_name": "forbidden"},
        )
        assert response.status_code == 403
        with session_factory.create_session() as session:
            assert session.get(Node, node_id) is None, "non-owner create must not persist a node row"

    def test_physical_pool_rejects_non_owner(self, owner_caller, non_owner_caller):
        assert owner_caller.get(_PHYSICAL).status_code == 200
        response = non_owner_caller.get(_PHYSICAL)
        assert response.status_code == 403

    def test_patch_rejects_non_owner(self, non_owner_caller, created_node):
        response = non_owner_caller.patch(
            f"{_MGMT}/{created_node['node_id']}",
            json={"display_name": "hijacked"},
        )
        assert response.status_code == 403

    def test_bind_rejects_non_owner(self, non_owner_caller, created_node):
        response = non_owner_caller.post(
            f"{_MGMT}/{created_node['node_id']}/bind",
            json={"physical_node_id": _unique_id("phys"), "internal_url": "http://x:9000"},
        )
        assert response.status_code == 403


# ─────────────── create ───────────────


class TestNodeCreate:
    def test_create_returns_201_with_full_logical_view(self, owner_caller, resource_pool):
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        view = _create_node(
            owner_caller,
            node_id,
            display_name="My Node",
            allowed_tenants=["ta-a", "ta-b"],
            max_apps=7,
        )
        assert set(view.keys()) == _LOGICAL_VIEW_KEYS
        assert view["node_id"] == node_id
        assert view["display_name"] == "My Node"
        assert view["allowed_tenants"] == "ta-a,ta-b"
        assert view["max_apps"] == 7
        # created = unbound + offline + not yet in any heartbeat window
        assert view["status"] == "offline"
        assert view["service_state"] == "serving"  # model default; bind resets it anyway
        assert view["deployment_enabled"] is True
        assert view["physical_node_id"] is None
        assert view["internal_url"] is None
        assert view["heartbeat_alive"] is False
        assert view["disk_free_gb"] is None
        assert view["disk_free_pct"] is None
        assert view["app_count"] == 0

    def test_create_duplicate_node_id_conflicts(self, owner_caller, resource_pool):
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        _create_node(owner_caller, node_id)
        response = owner_caller.post(_MGMT, json={"node_id": node_id})
        _assert_http_error(response, 409, "node_id_conflict")

    def test_create_concurrent_flush_conflict_maps_to_409(self, owner_caller, monkeypatch):
        """CR F4 backstop: pre-check passed but the flush races a concurrent insert —
        the raw IntegrityError must surface as 409 node_id_conflict, not a bare 500."""
        from sqlalchemy.exc import IntegrityError

        def _race_losing_create_node(*args, **kwargs):
            raise IntegrityError("INSERT INTO nodes ...", {}, Exception("duplicate key"))

        monkeypatch.setattr("controllers.console.agent.node_management.create_node", _race_losing_create_node)
        response = owner_caller.post(_MGMT, json={"node_id": _unique_id("ln")})
        _assert_http_error(response, 409, "node_id_conflict")

    def test_create_missing_node_id_is_invalid(self, owner_caller):
        response = owner_caller.post(_MGMT, json={"display_name": "no id"})
        _assert_http_error(response, 400, "invalid_node_request")

    def test_create_invalid_max_apps_is_invalid(self, owner_caller):
        response = owner_caller.post(_MGMT, json={"node_id": _unique_id("ln"), "max_apps": 0})
        _assert_http_error(response, 400, "invalid_node_request")

    def test_create_node_id_charset_and_reserved_rejected(self, owner_caller):
        # '/' → unaddressable via route; 'physical' shadows the static pool route; space 亦然
        for bad in ("a/b", "physical", "has space"):
            response = owner_caller.post(_MGMT, json={"node_id": bad})
            _assert_http_error(response, 400, "invalid_node_request")

    def test_create_and_patch_empty_allowed_tenants_widen_to_all(self, owner_caller, resource_pool):
        # '' (前端清空白名单) 与 [] 同语义 → '' = 全部租户; 'a,, b' 归一为 'a,b'
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        response = owner_caller.post(_MGMT, json={"node_id": node_id, "allowed_tenants": "ta-a,, ta-b"})
        assert response.status_code == 201, response.get_data(as_text=True)
        assert response.get_json()["allowed_tenants"] == "ta-a,ta-b"

        cleared = owner_caller.patch(f"{_MGMT}/{node_id}", json={"allowed_tenants": ""})
        assert cleared.status_code == 200, cleared.get_data(as_text=True)
        assert cleared.get_json()["allowed_tenants"] == ""


# ─────────────── patch / delete ───────────────


class TestNodePatchDelete:
    def test_patch_updates_business_fields_keeps_node_id(self, owner_caller, created_node):
        node_id = created_node["node_id"]
        response = owner_caller.patch(
            f"{_MGMT}/{node_id}",
            json={"display_name": "Renamed", "allowed_tenants": "ta-x", "max_apps": 3},
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        view = response.get_json()
        assert view["node_id"] == node_id
        assert view["display_name"] == "Renamed"
        assert view["allowed_tenants"] == "ta-x"
        assert view["max_apps"] == 3

    def test_patch_rejects_node_id_mutation(self, owner_caller, created_node):
        response = owner_caller.patch(
            f"{_MGMT}/{created_node['node_id']}",
            json={"node_id": "other-id"},
        )
        _assert_http_error(response, 400, "invalid_node_request")

    def test_patch_unknown_node_404(self, owner_caller):
        response = owner_caller.patch(f"{_MGMT}/{_unique_id('ln')}", json={"display_name": "nobody"})
        _assert_http_error(response, 404, "node_not_found")

    def test_delete_unbound_node_204(self, owner_caller, resource_pool):
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        _create_node(owner_caller, node_id)
        response = owner_caller.delete(f"{_MGMT}/{node_id}")
        assert response.status_code == 204
        assert response.get_data() == b""
        with session_factory.create_session() as session:
            assert session.get(Node, node_id) is None

    def test_delete_unknown_node_404(self, owner_caller):
        response = owner_caller.delete(f"{_MGMT}/{_unique_id('ln')}")
        _assert_http_error(response, 404, "node_not_found")

    def test_delete_bound_node_409_still_bound(self, owner_caller, bound_node):
        response = owner_caller.delete(f"{_MGMT}/{bound_node['node_id']}")
        _assert_http_error(response, 409, "node_still_bound")
        # row untouched
        with session_factory.create_session() as session:
            node = session.get(Node, bound_node["node_id"])
            assert node is not None
            assert node.physical_node_id == bound_node["physical_id"]

    def test_delete_node_with_app_binding_409_owns_app_bindings(self, owner_caller, resource_pool):
        from models.agent import Agent, AgentScope, AgentSource, AgentStatus

        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        _create_node(owner_caller, node_id)
        with session_factory.create_session() as session:
            app = App(
                tenant_id=str(uuid4()),
                name=f"qa-{uuid4().hex[:8]}",
                mode="agent",
                status="normal",
                enable_site=True,
                enable_api=True,
            )
            session.add(app)
            session.flush()
            # 活应用 = app 存在 + backing roster agent ACTIVE；残留 binding(app 已删) 不拦删除。
            session.add(
                Agent(
                    tenant_id=app.tenant_id,
                    name=app.name,
                    scope=AgentScope.ROSTER,
                    source=AgentSource.AGENT_APP,
                    app_id=app.id,
                    status=AgentStatus.ACTIVE,
                )
            )
            session.add(AgentAppNodeBinding(app_id=app.id, tenant_id=app.tenant_id, node_id=node_id))
            session.commit()
            app_id = app.id
        resource_pool["apps"].append(app_id)

        response = owner_caller.delete(f"{_MGMT}/{node_id}")
        _assert_http_error(response, 409, "node_owns_app_bindings")


# ─────────────── list views ───────────────


class TestNodeListViews:
    def test_list_nodes_contains_full_logical_view(self, owner_caller, created_node):
        node_id = created_node["node_id"]
        response = owner_caller.get(_MGMT)
        assert response.status_code == 200
        body = response.get_json()
        assert isinstance(body["nodes"], list)
        mine = [n for n in body["nodes"] if n["node_id"] == node_id]
        assert len(mine) == 1
        assert set(mine[0].keys()) == _LOGICAL_VIEW_KEYS
        assert mine[0]["display_name"] == "Base Node"

    def test_physical_pool_returns_resource_fields_only(self, owner_caller, resource_pool):
        physical_id = _unique_id("phys")
        resource_pool["redis_ids"].append(physical_id)
        internal_url = f"http://{physical_id}:9000"
        _simulate_live_node_key(physical_id, internal_url=internal_url, disk_free_gb=42.0)
        response = owner_caller.get(_PHYSICAL)
        assert response.status_code == 200
        body = response.get_json()
        assert isinstance(body["physical_nodes"], list)
        mine = [p for p in body["physical_nodes"] if p["physical_node_id"] == physical_id]
        assert len(mine) == 1
        view = mine[0]
        # exact shape: resource snapshot only, no business config leaked
        assert set(view.keys()) == _PHYSICAL_VIEW_KEYS
        assert view["heartbeat_alive"] is True
        assert view["internal_url"] == internal_url
        assert view["disk_free_gb"] == 42.0
        assert view["disk_free_pct"] == 55.5
        assert view["cpu_pct"] == 12.5
        assert view["mem_pct"] == 33.3

    def test_physical_pool_excludes_dead_heartbeat(self, owner_caller):
        physical_id = _unique_id("phys-dead")  # never heartbeats
        response = owner_caller.get(_PHYSICAL)
        assert response.status_code == 200
        ids = {p["physical_node_id"] for p in response.get_json()["physical_nodes"]}
        assert physical_id not in ids


# ─────────────── bind / unbind / actions ───────────────


class TestNodeBindActions:
    def test_bind_success_flips_node_online_and_hides_physical(self, owner_caller, bound_node):
        view = bound_node["view"]
        physical_id = bound_node["physical_id"]
        assert view["physical_node_id"] == physical_id
        assert view["internal_url"] == f"http://{physical_id}:9000"
        assert view["status"] == "online"
        assert view["service_state"] == "serving"
        # heartbeat from the physical id is surfaced on the logical view (freshly-bound window)
        assert view["heartbeat_alive"] is True
        assert view["disk_free_gb"] == 42.0
        # a bound physical leaves the resource pool
        response = owner_caller.get(_PHYSICAL)
        pool_ids = {p["physical_node_id"] for p in response.get_json()["physical_nodes"]}
        assert physical_id not in pool_ids

    def test_bind_target_without_heartbeat_409(self, owner_caller, created_node):
        dead_physical = _unique_id("phys-dead")  # no heartbeat keys written
        response = owner_caller.post(
            f"{_MGMT}/{created_node['node_id']}/bind",
            json={"physical_node_id": dead_physical, "internal_url": "http://dead:9000"},
        )
        _assert_http_error(response, 409, "physical_node_unavailable")

    def test_bind_unknown_logical_node_404(self, owner_caller, resource_pool):
        physical_id = _unique_id("phys")
        resource_pool["redis_ids"].append(physical_id)
        _simulate_live_node_key(physical_id)
        response = owner_caller.post(
            f"{_MGMT}/{_unique_id('ln')}/bind",
            json={"physical_node_id": physical_id, "internal_url": f"http://{physical_id}:9000"},
        )
        _assert_http_error(response, 404, "node_not_found")

    def test_bind_conflict_logical_already_bound(self, owner_caller, bound_node, resource_pool):
        other_physical = _unique_id("phys")
        resource_pool["redis_ids"].append(other_physical)
        _simulate_live_node_key(other_physical)
        response = owner_caller.post(
            f"{_MGMT}/{bound_node['node_id']}/bind",
            json={"physical_node_id": other_physical, "internal_url": f"http://{other_physical}:9000"},
        )
        _assert_http_error(response, 409, "binding_conflict")

    def test_bind_conflict_physical_bound_elsewhere(self, owner_caller, bound_node, resource_pool):
        other_node_id = _unique_id("ln")
        resource_pool["nodes"].append(other_node_id)
        _create_node(owner_caller, other_node_id)
        response = owner_caller.post(
            f"{_MGMT}/{other_node_id}/bind",
            json={
                "physical_node_id": bound_node["physical_id"],
                "internal_url": "http://elsewhere:9000",
            },
        )
        _assert_http_error(response, 409, "binding_conflict")

    def test_unbind_detaches_and_returns_physical_to_pool(self, owner_caller, bound_node):
        node_id, physical_id = bound_node["node_id"], bound_node["physical_id"]
        response = owner_caller.post(f"{_MGMT}/{node_id}/unbind")
        assert response.status_code == 200, response.get_data(as_text=True)
        view = response.get_json()
        assert view["physical_node_id"] is None
        assert view["internal_url"] is None
        assert view["status"] == "offline"
        # the still-heartbeating physical re-enters the resource pool
        pool = owner_caller.get(_PHYSICAL).get_json()["physical_nodes"]
        assert physical_id in {p["physical_node_id"] for p in pool}

    def test_action_on_unbound_node_400(self, owner_caller, created_node):
        node_id = created_node["node_id"]
        for action in ("unbind", "offline", "online", "deployment-off", "deployment-on"):
            response = owner_caller.post(f"{_MGMT}/{node_id}/{action}")
            _assert_http_error(response, 400, "node_not_bound")

    def test_offline_then_online_roundtrip(self, owner_caller, bound_node):
        node_id = bound_node["node_id"]
        offline = owner_caller.post(f"{_MGMT}/{node_id}/offline")
        assert offline.status_code == 200, offline.get_data(as_text=True)
        assert offline.get_json()["service_state"] == "offline"
        assert offline.get_json()["physical_node_id"] == bound_node["physical_id"]
        online = owner_caller.post(f"{_MGMT}/{node_id}/online")
        assert online.status_code == 200, online.get_data(as_text=True)
        assert online.get_json()["service_state"] == "serving"

    def test_availability_reason_transitions(self, owner_caller, bound_node):
        """A3 availability 端点: serving → offline/unbound ⇒ node_maintenance。"""
        from models.agent import Agent

        node_id = bound_node["node_id"]
        app_id = str(uuid4())
        with session_factory.create_session() as session:
            session.add(AgentAppNodeBinding(app_id=app_id, tenant_id=str(uuid4()), node_id=node_id))
            session.add(
                Agent(
                    tenant_id=str(uuid4()),
                    name="avail-test",
                    agent_kind="dify_agent",
                    scope="roster",
                    source="roster",
                    backing_app_id=app_id,
                )
            )
            agent = session.scalar(select(Agent).where(Agent.backing_app_id == app_id))
            session.commit()
            real_agent_id = str(agent.id)

        # serving
        serving = owner_caller.get(f"{_MGMT_BASE}/agent/{real_agent_id}/preview/availability")
        assert serving.status_code == 200, serving.get_data(as_text=True)
        assert serving.get_json() == {"available": True, "reason": None}

        # offline → node_maintenance
        offline = owner_caller.post(f"{_MGMT}/{node_id}/offline")
        assert offline.status_code == 200
        down = owner_caller.get(f"{_MGMT_BASE}/agent/{real_agent_id}/preview/availability")
        assert down.get_json() == {"available": False, "reason": "node_maintenance"}

        # unbound physical node → same user-facing maintenance state
        online = owner_caller.post(f"{_MGMT}/{node_id}/online")
        assert online.status_code == 200
        unbound = owner_caller.post(f"{_MGMT}/{node_id}/unbind")
        assert unbound.status_code == 200
        detached = owner_caller.get(f"{_MGMT_BASE}/agent/{real_agent_id}/preview/availability")
        assert detached.get_json() == {"available": False, "reason": "node_maintenance"}

        # 清理 agent
        with session_factory.create_session() as session:
            session.execute(delete(Agent).where(Agent.id == agent.id))
            session.commit()

    def test_offline_fans_out_stop_instance_for_live_containers(self, owner_caller, bound_node, monkeypatch):
        """A 方案: 下线时逐 live 实例调节点 /instances/stop(best-effort, 不阻断下线)。"""
        from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

        node_id = bound_node["node_id"]
        app_a, app_b = str(uuid4()), str(uuid4())
        resource_pool_apps = (app_a, app_b)
        with session_factory.create_session() as session:
            session.add_all(
                [
                    AgentAppNodeBinding(app_id=app_a, tenant_id=str(uuid4()), node_id=node_id),
                    AgentAppNodeBinding(app_id=app_b, tenant_id=str(uuid4()), node_id=node_id),
                ]
            )
            session.commit()
        for app_id, role, status in (
            (app_a, RuntimeRole.PREVIEW, AppInstanceStatus.RUNNING),
            (app_b, RuntimeRole.PUBLISHED, AppInstanceStatus.READY),
            (app_a, RuntimeRole.PUBLISHED, AppInstanceStatus.STOPPED),
        ):
            with session_factory.create_session() as session:
                session.add(
                    AgentAppInstance(
                        app_id=app_id,
                        tenant_id=str(uuid4()),
                        runtime_role=role,
                        node_id=node_id,
                        status=status,
                        local_data_path=f"/apps/{role.value}/{app_id}",
                    )
                )
                session.commit()

        stops: list[tuple[str, str]] = []
        order: list[str] = []

        class _RecordingClient:
            def __init__(self, **kwargs):
                pass

            def set_self_config(self, payload):
                order.append(f"state:{payload['service_state']}")
                return {"applied": True}

            def stop_instance(self, key):
                stops.append((key.app_id, key.role.value))
                order.append("stop")
                return {"stopped": True}

        monkeypatch.setattr("core.agent_sdk.adapters.node_agent_client.NodeAgentClient", _RecordingClient)

        response = owner_caller.post(f"{_MGMT}/{node_id}/offline")
        assert response.status_code == 200, response.get_data(as_text=True)

        # 只对 RUNNING/READY 两个 live 实例发停止; STOPPED 不重复停
        assert sorted(stops) == sorted([(app_a, "preview"), (app_b, "published")])
        # 拦先于停: 先推 offline, 之后才停容器
        assert order[:2] == ["state:offline", "stop"]

        # 清理 instance 行(resource_pool 只管 nodes/apps, instance 行需手清)
        with session_factory.create_session() as session:
            session.execute(delete(AgentAppInstance).where(AgentAppInstance.app_id.in_(resource_pool_apps)))
            session.commit()

    def test_deployment_off_then_on_roundtrip(self, owner_caller, bound_node):
        node_id = bound_node["node_id"]
        off = owner_caller.post(f"{_MGMT}/{node_id}/deployment-off")
        assert off.status_code == 200, off.get_data(as_text=True)
        assert off.get_json()["deployment_enabled"] is False
        on = owner_caller.post(f"{_MGMT}/{node_id}/deployment-on")
        assert on.status_code == 200, on.get_data(as_text=True)
        assert on.get_json()["deployment_enabled"] is True


# ─────────────── node apps (换机辅助) ───────────────


class TestNodeApps:
    def test_apps_empty_when_no_bindings(self, owner_caller, created_node):
        response = owner_caller.get(f"{_MGMT}/{created_node['node_id']}/apps")
        assert response.status_code == 200
        body = response.get_json()
        assert body == {"apps": []}

    def test_apps_lists_bound_app_id_and_name(self, owner_caller, resource_pool):
        from models.agent import Agent, AgentScope, AgentSource, AgentStatus

        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        _create_node(owner_caller, node_id)
        with session_factory.create_session() as session:
            app = App(
                tenant_id=str(uuid4()),
                name=f"qa-app-{uuid4().hex[:8]}",
                mode="agent",
                status="normal",
                enable_site=True,
                enable_api=True,
            )
            session.add(app)
            session.flush()
            session.add(
                Agent(
                    tenant_id=app.tenant_id,
                    name=app.name,
                    scope=AgentScope.ROSTER,
                    source=AgentSource.AGENT_APP,
                    app_id=app.id,
                    status=AgentStatus.ACTIVE,
                )
            )
            session.add(AgentAppNodeBinding(app_id=app.id, tenant_id=app.tenant_id, node_id=node_id))
            session.commit()
            app_id, app_name = app.id, app.name
        resource_pool["apps"].append(app_id)
        response = owner_caller.get(f"{_MGMT}/{node_id}/apps")
        assert response.status_code == 200
        apps = response.get_json()["apps"]
        mine = [a for a in apps if a["app_id"] == app_id]
        assert mine == [{"app_id": app_id, "name": app_name}]
        # app_count reflects the binding on read paths
        listing = owner_caller.get(_MGMT).get_json()["nodes"]
        mine_node = [n for n in listing if n["node_id"] == node_id]
        assert mine_node and mine_node[0]["app_count"] == 1

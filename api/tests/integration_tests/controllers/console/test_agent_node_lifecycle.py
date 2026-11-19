"""Integration tests for the logical-node lifecycle (agent-node-logical-binding).

Full-stack: real HTTP (Flask test client) + MySQL + Redis. Covers the
management plane (``/console/api/agent-nodes/mgmt*``), the placement selector
(``GET /console/api/agent-nodes``), and their interplay with the internal
register endpoint:

- AC-1: an unbound physical appears only in the resource pool, never in the
  placement selector, and never creates a ``nodes`` row.
- AC-3/AC-9: bind puts the logical node online and into the placement selector;
  ``internal_url`` is management-only and never reaches the selector payload.
- AC-4: bind sweeps the logical node's stale live instances (RUNNING/READY/
  STOPPED -> UNAVAILABLE), verified via the Redis reverse index path.
- AC-5: the 1:1 binding rule rejects conflicts in both directions.
- AC-7: ``offline`` stops service and is never flipped back by node
  registration; ``online`` restores the selector entry.
"""

from __future__ import annotations

from collections.abc import Generator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask.testing import FlaskClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from configs import dify_config
from extensions.ext_database import db
from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name
from libs.datetime_utils import naive_utc_now
from libs.token import generate_csrf_token
from models import Account, Tenant, TenantAccountJoin
from models.account import AccountStatus, TenantAccountRole
from models.agent_app_instance import (
    AgentAppInstance,
    AppInstanceStatus,
    Node,
    NodeStatus,
    ServiceState,
)
from services.account_service import AccountService

_INTERNAL_BASE = "/console/api/agent-nodes"
_MGMT_BASE = "/console/api/agent-nodes/mgmt"
_MEMBERS_NAME = "agent:node:members"
_INSTANCE_INDEX_TEMPLATE = "agent_node_instances:{node_id}"

# The values wired through ``_build_self_config_response`` for a freshly bound,
# healthy logical node.
_SERVING = ServiceState.SERVING.value
_OFFLINE_SVC = ServiceState.OFFLINE.value


# ---------------------------------------------------------------------------
# helpers — mirror ``RedisRuntimeState`` key layout exactly
# ---------------------------------------------------------------------------


def _heartbeat_key(node_id: str) -> str:
    return serialize_redis_name(f"agent:node:heartbeat:{node_id}")


def _resource_key(node_id: str) -> str:
    return serialize_redis_name(f"agent:node:resource:{node_id}")


def _members_key() -> str:
    return serialize_redis_name(_MEMBERS_NAME)


def _instance_index_key(node_id: str) -> str:
    return serialize_redis_name(_INSTANCE_INDEX_TEMPLATE.format(node_id=node_id))


def _simulate_online(node_id: str, internal_url: str, *, disk_free_gb: float = 100.0) -> None:
    """Publish heartbeat + resource snapshot for ``node_id`` like a live Node Agent."""
    from core.agent_sdk.adapters.redis_runtime_state import NodeResource

    resource = NodeResource(
        node_id=node_id,
        disk_free_pct=80.0,
        disk_free_gb=disk_free_gb,
        cpu_pct=5.0,
        mem_pct=10.0,
        internal_url=internal_url,
    )
    redis_client.setex(_heartbeat_key(node_id), 30, "1")
    redis_client.setex(_resource_key(node_id), 30, resource.model_dump_json())
    redis_client.sadd(_members_key(), node_id)


def _cleanup_node_keys(node_id: str) -> None:
    redis_client.delete(_heartbeat_key(node_id), _resource_key(node_id))
    redis_client.srem(_members_key(), node_id)


def _console_headers(client: FlaskClient, auth_header: dict[str, str], account_id: str) -> dict[str, str]:
    """Console login headers incl. the double-submit CSRF pair that
    ``libs.login.login_required`` enforces on every non-OPTIONS request.

    The cookie half is planted through the client's cookie jar — werkzeug 3.x
    test clients drop a user-supplied ``Cookie`` header.
    """
    csrf = generate_csrf_token(account_id)
    client.set_cookie("csrf_token", csrf)
    return {**auth_header, "X-CSRF-Token": csrf}


def _create_logical_node(client: FlaskClient, headers: dict[str, str], node_id: str, **extra) -> dict:
    res = client.post(_MGMT_BASE, json={"node_id": node_id, **extra}, headers=headers)
    assert res.status_code == 201, res.get_data(as_text=True)
    return res.get_json()


def _bind(client: FlaskClient, headers: dict[str, str], node_id: str, *, physical_node_id: str, internal_url: str):
    return client.post(
        f"{_MGMT_BASE}/{node_id}/bind",
        json={"physical_node_id": physical_node_id, "internal_url": internal_url},
        headers=headers,
    )


def _action(client: FlaskClient, headers: dict[str, str], node_id: str, action: str):
    return client.post(f"{_MGMT_BASE}/{node_id}/{action}", headers=headers)


def _placement_node_ids(client: FlaskClient, headers: dict[str, str]) -> list[str]:
    res = client.get(_INTERNAL_BASE, headers=headers)
    assert res.status_code == 200, res.get_data(as_text=True)
    return [item["node_id"] for item in res.get_json()["nodes"]]


def _pool_node_ids(client: FlaskClient, headers: dict[str, str]) -> list[str]:
    res = client.get(f"{_MGMT_BASE}/physical", headers=headers)
    assert res.status_code == 200, res.get_data(as_text=True)
    return [item["physical_node_id"] for item in res.get_json()["physical_nodes"]]


def _get_node_row(flask_app, node_id: str) -> Node | None:
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            return session.get(Node, node_id)


def _count_nodes_by_physical(flask_app, physical_node_id: str) -> int:
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            return int(
                session.scalar(
                    select(func.count()).select_from(Node).where(Node.physical_node_id == physical_node_id)
                )
                or 0
            )


def _create_live_instance(flask_app, *, node_id: str, tenant_id: str) -> str:
    """Fabricate one RUNNING instance row + its Redis reverse-index membership;
    returns the new instance id."""
    from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            instance = AgentAppInstance(
                app_id=str(uuid4()),
                tenant_id=tenant_id,
                runtime_role=RuntimeRole.PREVIEW,
                node_id=node_id,
                status=AppInstanceStatus.RUNNING,
                local_data_path=f"/tmp/it-{uuid4().hex[:8]}",
                generation=0,
            )
            session.add(instance)
            session.commit()
            instance_id = instance.id
    redis_client.sadd(_instance_index_key(node_id), instance_id)
    return instance_id


def _get_instance_row(flask_app, instance_id: str) -> AgentAppInstance | None:
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            return session.get(AgentAppInstance, instance_id)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def control_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {dify_config.AGENT_NODE_CONTROL_TOKEN}"}


@pytest.fixture
def owner_account(flask_app) -> Generator[SimpleNamespace, None, None]:
    """A fresh OWNER account on its own tenant (self-contained arrangement).

    The shared ``setup_account`` fixture in ``tests/integration_tests/conftest.py``
    re-installs via ``RegisterService.setup``, which hard-fails on a shared dev DB
    that already carries a ``dify_setups`` row (PRIMARY UNIQUE on ``version``).
    This fixture instead rows-up the minimal OWNER shape the decorators gate on;
    teardown removes exactly the rows it created.
    """
    rand = uuid4().hex[:8]
    with flask_app.app_context():
        with Session(bind=db.engine, expire_on_commit=False) as session:
            tenant = Tenant(name=f"it-tenant-{rand}", status="normal")
            account = Account(email=f"agent-node-it-{rand}@example.com", name=f"agent-node-it-{rand}")
            account.status = AccountStatus.ACTIVE
            account.initialized_at = naive_utc_now()
            session.add_all([tenant, account])
            session.flush()
            join = TenantAccountJoin(
                tenant_id=tenant.id,
                account_id=account.id,
                role=TenantAccountRole.OWNER,
                current=True,
            )
            session.add(join)
            session.commit()
            result = SimpleNamespace(account_id=account.id, tenant_id=tenant.id)
    yield result
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            session.execute(delete(TenantAccountJoin).where(TenantAccountJoin.account_id == result.account_id))
            session.execute(delete(Account).where(Account.id == result.account_id))
            session.execute(delete(Tenant).where(Tenant.id == result.tenant_id))
            session.commit()


@pytest.fixture
def console_headers(flask_app, owner_account: SimpleNamespace, test_client: FlaskClient) -> dict[str, str]:
    """Console OWNER headers: Bearer JWT + double-submit CSRF."""
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            account = session.get(Account, owner_account.account_id)
            assert account is not None
            token = AccountService.get_account_jwt_token(account)
    return _console_headers(test_client, {"Authorization": f"Bearer {token}"}, owner_account.account_id)


@pytest.fixture
def tenant_id(owner_account: SimpleNamespace) -> str:
    return owner_account.tenant_id


@pytest.fixture
def registry(flask_app) -> Generator[SimpleNamespace, None, None]:
    """Track rows/keys this test file creates and drop them on teardown."""
    reg = SimpleNamespace(logical_node_ids=[], physical_node_ids=[], instance_ids=[])
    yield reg

    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            if reg.instance_ids:
                session.execute(delete(AgentAppInstance).where(AgentAppInstance.id.in_(reg.instance_ids)))
            if reg.logical_node_ids:
                session.execute(delete(Node).where(Node.node_id.in_(reg.logical_node_ids)))
            session.commit()
    for node_id in [*reg.logical_node_ids, *reg.physical_node_ids]:
        _cleanup_node_keys(node_id)
        redis_client.delete(_instance_index_key(node_id))


# ---------------------------------------------------------------------------
# AC-1 — resource pool vs. world
# ---------------------------------------------------------------------------


class TestUnboundLifecycle:
    def test_unbound_register_lands_only_in_resource_pool(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        console_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        internal_url = "http://172.16.0.11:8100"
        registry.physical_node_ids.append(physical_id)

        res = test_client.post(
            f"{_INTERNAL_BASE}/register",
            json={"physical_node_id": physical_id, "internal_url": internal_url},
            headers=control_headers,
        )
        assert res.status_code == 200, res.get_data(as_text=True)
        assert res.get_json() == {"bound": False}

        # The physical then starts heartbeating; the pool must pick it up.
        _simulate_online(physical_id, internal_url)

        pool_ids = _pool_node_ids(test_client, console_headers)
        assert physical_id in pool_ids

        pool_res = test_client.get(f"{_MGMT_BASE}/physical", headers=console_headers)
        view = next(p for p in pool_res.get_json()["physical_nodes"] if p["physical_node_id"] == physical_id)
        assert view["internal_url"] == internal_url
        assert view["heartbeat_alive"] is True
        assert view["disk_free_gb"] == 100.0

        # Placement selector never sees physical identities.
        assert _placement_node_ids(test_client, console_headers) == [] or physical_id not in _placement_node_ids(
            test_client, console_headers
        )

        # No ``nodes`` row was created for it.
        assert _count_nodes_by_physical(flask_app, physical_id) == 0
        assert _get_node_row(flask_app, physical_id) is None


# ---------------------------------------------------------------------------
# AC-3 / AC-9 — bind: online + selector entry; internal_url stays mgmt-only
# ---------------------------------------------------------------------------


class TestBindLifecycle:
    def test_bind_places_logical_node_in_selector_and_leaks_no_address(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        node_id = f"ln-lc-{uuid4().hex[:8]}"
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        internal_url = "http://172.16.0.21:8100"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        created = _create_logical_node(test_client, console_headers, node_id, display_name="LC Node A")
        assert created["status"] == "offline"
        assert created["physical_node_id"] is None

        _simulate_online(physical_id, internal_url)
        res = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert res.status_code == 200, res.get_data(as_text=True)
        view = res.get_json()
        assert view["node_id"] == node_id
        assert view["status"] == NodeStatus.ONLINE.value
        assert view["service_state"] == _SERVING
        assert view["deployment_enabled"] is True
        assert view["physical_node_id"] == physical_id
        assert view["internal_url"] == internal_url
        assert view["heartbeat_alive"] is True
        assert view["disk_free_gb"] == 100.0

        # Durable attachment landed on the single nodes row.
        row = _get_node_row(flask_app, node_id)
        assert row is not None
        assert row.physical_node_id == physical_id
        assert row.internal_url == internal_url
        assert row.status == NodeStatus.ONLINE
        assert row.last_seen is not None

        # AC-3: after binding, the effective runtime identity is the logical id —
        # the physical flips its heartbeat to the logical id on next config-pull.
        _simulate_online(node_id, internal_url)

        # Placement selector lists the logical node …
        sel_res = test_client.get(_INTERNAL_BASE, headers=console_headers)
        assert sel_res.status_code == 200, sel_res.get_data(as_text=True)
        items = sel_res.get_json()["nodes"]
        selected = [item for item in items if item["node_id"] == node_id]
        assert len(selected) == 1
        item = selected[0]
        assert item["display_name"] == "LC Node A"
        assert item["online"] is True
        assert item["heartbeat_alive"] is True

        # … and AC-9: the selector never carries internal_url (mgmt surface only).
        assert "internal_url" not in item
        assert "physical_node_id" not in item

        # The bound physical leaves the resource pool while bound.
        assert physical_id not in _pool_node_ids(test_client, console_headers)

        # Management list still exposes the bound address (admin-only surface).
        mgmt_res = test_client.get(_MGMT_BASE, headers=console_headers)
        assert mgmt_res.status_code == 200, mgmt_res.get_data(as_text=True)
        mgmt_view = next(item for item in mgmt_res.get_json()["nodes"] if item["node_id"] == node_id)
        assert mgmt_view["internal_url"] == internal_url
        assert mgmt_view["physical_node_id"] == physical_id


# ---------------------------------------------------------------------------
# AC-2 — create path guards (duplicate node_id)
# ---------------------------------------------------------------------------


class TestCreateGuards:
    def test_duplicate_node_id_is_conflict(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
    ) -> None:
        node_id = f"ln-lc-dup-{uuid4().hex[:8]}"
        registry.logical_node_ids.append(node_id)

        _create_logical_node(test_client, console_headers, node_id)
        res = test_client.post(_MGMT_BASE, json={"node_id": node_id}, headers=console_headers)

        assert res.status_code == 409, res.get_data(as_text=True)
        assert res.get_json()["code"] == "node_id_conflict"

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"node_id": ""},
            {"node_id": "n" * 256},
            {"node_id": "ok", "max_apps": 0},
            {"node_id": "ok", "max_apps": -1},
            {"node_id": "ok", "allowed_tenants": ["a", ""]},
        ],
    )
    def test_invalid_create_payload_is_rejected(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        payload,
    ) -> None:
        res = test_client.post(_MGMT_BASE, json=payload, headers=console_headers)

        assert res.status_code == 400, res.get_data(as_text=True)
        assert res.get_json()["code"] == "invalid_node_request"


# ---------------------------------------------------------------------------
# AC-5 — 1:1 binding conflicts
# ---------------------------------------------------------------------------


class TestBindingConflicts:
    def test_double_bind_is_rejected_in_both_directions(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        node_a = f"ln-lc-a-{uuid4().hex[:8]}"
        node_b = f"ln-lc-b-{uuid4().hex[:8]}"
        physical_1 = f"ph-lc-1-{uuid4().hex[:8]}"
        physical_2 = f"ph-lc-2-{uuid4().hex[:8]}"
        registry.logical_node_ids += [node_a, node_b]
        registry.physical_node_ids += [physical_1, physical_2]

        _create_logical_node(test_client, console_headers, node_a)
        _create_logical_node(test_client, console_headers, node_b)

        url_1, url_2 = "http://172.16.1.1:8100", "http://172.16.1.2:8100"
        _simulate_online(physical_1, url_1)
        _simulate_online(physical_2, url_2)

        first = _bind(test_client, console_headers, node_a, physical_node_id=physical_1, internal_url=url_1)
        assert first.status_code == 200, first.get_data(as_text=True)

        # Same physical onto another logical node → binding_conflict.
        conflict_physical = _bind(
            test_client, console_headers, node_b, physical_node_id=physical_1, internal_url=url_1
        )
        assert conflict_physical.status_code == 409, conflict_physical.get_data(as_text=True)
        assert conflict_physical.get_json()["code"] == "binding_conflict"

        # Same logical node onto another physical → binding_conflict.
        conflict_logical = _bind(
            test_client, console_headers, node_a, physical_node_id=physical_2, internal_url=url_2
        )
        assert conflict_logical.status_code == 409, conflict_logical.get_data(as_text=True)
        assert conflict_logical.get_json()["code"] == "binding_conflict"

        # Bind target without a live heartbeat → physical_node_unavailable.
        dead_physical = f"ph-lc-dead-{uuid4().hex[:8]}"
        unavailable = _bind(
            test_client,
            console_headers,
            node_b,
            physical_node_id=dead_physical,
            internal_url="http://172.16.9.9:8100",
        )
        assert unavailable.status_code == 409, unavailable.get_data(as_text=True)
        assert unavailable.get_json()["code"] == "physical_node_unavailable"

        # Neither conflict disturbed the persisted bindings.
        row_a = _get_node_row(flask_app, node_a)
        row_b = _get_node_row(flask_app, node_b)
        assert row_a is not None and row_a.physical_node_id == physical_1
        assert row_b is not None and row_b.physical_node_id is None


# ---------------------------------------------------------------------------
# AC-4 — bind sweeps stale live instances
# ---------------------------------------------------------------------------


class TestBindSweepsStaleInstances:
    def test_bind_marks_preexisting_live_instances_unavailable(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
        tenant_id: str,
    ) -> None:
        node_id = f"ln-lc-{uuid4().hex[:8]}"
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        _create_logical_node(test_client, console_headers, node_id)

        # A stale live instance left over from the previous physical (换机).
        stale_id = _create_live_instance(flask_app, node_id=node_id, tenant_id=tenant_id)
        registry.instance_ids.append(stale_id)
        staged = _get_instance_row(flask_app, stale_id)
        assert staged is not None and staged.status == AppInstanceStatus.RUNNING

        internal_url = "http://172.16.0.31:8100"
        _simulate_online(physical_id, internal_url)
        res = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert res.status_code == 200, res.get_data(as_text=True)

        swept = _get_instance_row(flask_app, stale_id)
        assert swept is not None
        assert swept.status == AppInstanceStatus.UNAVAILABLE
        # The sweep also prunes the Redis reverse index, so re-sweeps are no-ops.
        remaining = redis_client.smembers(_instance_index_key(node_id))
        remaining = {m.decode() if isinstance(m, bytes) else m for m in remaining}
        assert stale_id not in remaining


# ---------------------------------------------------------------------------
# unbind — logical node detaches, physical returns to the pool
# ---------------------------------------------------------------------------


class TestUnbindLifecycle:
    def test_unbind_releases_both_sides_and_physical_returns_to_pool(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        node_id = f"ln-lc-{uuid4().hex[:8]}"
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        internal_url = "http://172.16.0.41:8100"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        _create_logical_node(test_client, console_headers, node_id)
        _simulate_online(physical_id, internal_url)
        bind_res = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert bind_res.status_code == 200, bind_res.get_data(as_text=True)
        assert node_id in _placement_node_ids(test_client, console_headers)

        res = _action(test_client, console_headers, node_id, "unbind")
        assert res.status_code == 200, res.get_data(as_text=True)
        view = res.get_json()
        assert view["physical_node_id"] is None
        assert view["internal_url"] is None
        assert view["status"] == NodeStatus.OFFLINE.value
        # Switches survive unbind; they take effect again on the next bind.
        assert view["service_state"] == _SERVING
        assert view["deployment_enabled"] is True

        row = _get_node_row(flask_app, node_id)
        assert row is not None
        assert row.physical_node_id is None
        assert row.internal_url is None
        assert row.status == NodeStatus.OFFLINE
        assert row.service_state == ServiceState.SERVING

        # Unbound node drops out of the placement selector …
        assert node_id not in _placement_node_ids(test_client, console_headers)
        # … while the still-heartbeating physical returns to the resource pool.
        assert physical_id in _pool_node_ids(test_client, console_headers)

        # And can be bound again (1:1 released symmetrically).
        rebind = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert rebind.status_code == 200, rebind.get_data(as_text=True)
        assert rebind.get_json()["physical_node_id"] == physical_id


# ---------------------------------------------------------------------------
# AC-7 — offline/online vs. registration
# ---------------------------------------------------------------------------


class TestOfflineOnlineLifecycle:
    def test_offline_is_sticky_and_online_restores_selector(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        control_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        node_id = f"ln-lc-{uuid4().hex[:8]}"
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        internal_url = "http://172.16.0.51:8100"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        _create_logical_node(test_client, console_headers, node_id)
        _simulate_online(physical_id, internal_url)
        bind_res = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert bind_res.status_code == 200, bind_res.get_data(as_text=True)

        res = _action(test_client, console_headers, node_id, "offline")
        assert res.status_code == 200, res.get_data(as_text=True)
        assert res.get_json()["service_state"] == _OFFLINE_SVC
        row = _get_node_row(flask_app, node_id)
        assert row is not None and row.service_state == ServiceState.OFFLINE

        # A physical restart re-registers; that must NOT flip service back on
        # (PRD state semantics: 下线状态不被重启/重注册冲掉).
        register_res = test_client.post(
            f"{_INTERNAL_BASE}/register",
            json={"physical_node_id": physical_id, "internal_url": internal_url},
            headers=control_headers,
        )
        assert register_res.status_code == 200, register_res.get_data(as_text=True)
        register_body = register_res.get_json()
        assert register_body["bound"] is True
        assert register_body["service_state"] == _OFFLINE_SVC
        row = _get_node_row(flask_app, node_id)
        assert row is not None and row.service_state == ServiceState.OFFLINE

        # Offlined node is out of the placement pool (old apps keep running data).
        assert node_id not in _placement_node_ids(test_client, console_headers)

        res = _action(test_client, console_headers, node_id, "online")
        assert res.status_code == 200, res.get_data(as_text=True)
        assert res.get_json()["service_state"] == _SERVING
        row = _get_node_row(flask_app, node_id)
        assert row is not None and row.service_state == ServiceState.SERVING
        assert node_id in _placement_node_ids(test_client, console_headers)


# ---------------------------------------------------------------------------
# FR-4 — deployment toggle drives selector visibility
# ---------------------------------------------------------------------------


class TestDeploymentToggle:
    def test_deployment_toggle_hides_and_restores_selector_entry(
        self,
        test_client: FlaskClient,
        console_headers: dict[str, str],
        registry: SimpleNamespace,
    ) -> None:
        node_id = f"ln-lc-{uuid4().hex[:8]}"
        physical_id = f"ph-lc-{uuid4().hex[:8]}"
        internal_url = "http://172.16.0.61:8100"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        _create_logical_node(test_client, console_headers, node_id)

        # Unbound logical node is never selectable, whatever the switches say.
        assert node_id not in _placement_node_ids(test_client, console_headers)

        _simulate_online(physical_id, internal_url)
        bind_res = _bind(test_client, console_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert bind_res.status_code == 200, bind_res.get_data(as_text=True)
        assert bind_res.get_json()["deployment_enabled"] is True
        assert node_id in _placement_node_ids(test_client, console_headers)

        off_res = _action(test_client, console_headers, node_id, "deployment-off")
        assert off_res.status_code == 200, off_res.get_data(as_text=True)
        assert off_res.get_json()["deployment_enabled"] is False

        # Bound + serving + deployment-off → hidden from the selector (FR-4).
        assert node_id not in _placement_node_ids(test_client, console_headers)

        on_res = _action(test_client, console_headers, node_id, "deployment-on")
        assert on_res.status_code == 200, on_res.get_data(as_text=True)
        assert on_res.get_json()["deployment_enabled"] is True
        assert node_id in _placement_node_ids(test_client, console_headers)

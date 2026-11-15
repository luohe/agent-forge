"""E1 regression tests (agent-node-logical-binding): endpoints this requirement
must NOT have broken.

- 内部面 (Node → console, CONTROL_TOKEN Bearer): ``GET /agent-nodes/bindings/{id}``
  and ``POST /agent-nodes/tool-calls`` keep their auth + wire error shapes
  (「接口与数据契约」§2 「不变」; error body `{type/error}` from the Node model-proxy).
- Placement: the creation-time selector ``GET /agent-nodes`` still serves the
  console-auth placement view (bound + serving + deployment-enabled logical
  nodes; no internal_url leak), and the create-app node validation path still
  rejects bad node selections.

Spot checks only (抽查) — the full behavioural suites live in their own features.

Self-contained bootstrap: see test_node_management.py (conftest in this branch is
not importable; run with ``--noconftest``).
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
from sqlalchemy import delete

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

from app_factory import create_app  # noqa: E402

_CACHED_APP: Flask = create_app()

from configs import dify_config  # noqa: E402
from core.agent_sdk.adapters.redis_runtime_state import NodeResource  # noqa: E402
from core.db.session_factory import session_factory  # noqa: E402
from constants import COOKIE_NAME_CSRF_TOKEN, HEADER_NAME_CSRF_TOKEN  # noqa: E402
from extensions.ext_redis import redis_client  # noqa: E402
from extensions.redis_names import serialize_redis_name  # noqa: E402
from libs.datetime_utils import naive_utc_now  # noqa: E402
from libs.token import _real_cookie_name, generate_csrf_token  # noqa: E402
from models import Account, Tenant, TenantAccountJoin  # noqa: E402
from models.account import AccountStatus, TenantAccountRole  # noqa: E402
from models.agent_app_instance import Node  # noqa: E402
from services.account_service import AccountService  # noqa: E402

_SELECTOR = "/console/api/agent-nodes"
_MGMT = "/console/api/agent-nodes/mgmt"
_CREATE_APP = "/console/api/agent"


# ─────────────── helpers ───────────────


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


class ConsoleCaller:
    """Per-account console requester over one shared Flask test client.

    Re-stamps the CSRF cookie before every request so the same test client can
    serve more than one account within a test (see test_node_management.py).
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


def _simulate_live_node_key(node_key: str, *, disk_free_gb: float = 42.0) -> None:
    resource = NodeResource(
        node_id=node_key,
        disk_free_pct=55.5,
        disk_free_gb=disk_free_gb,
        cpu_pct=12.5,
        mem_pct=33.3,
        active_apps=0,
        internal_url=None,
    )
    redis_client.setex(serialize_redis_name(f"agent:node:heartbeat:{node_key}"), 30, "1")
    redis_client.setex(serialize_redis_name(f"agent:node:resource:{node_key}"), 30, resource.model_dump_json())
    redis_client.sadd(serialize_redis_name("agent:node:members"), node_key)


def _control_headers() -> dict[str, str]:
    token = dify_config.AGENT_NODE_CONTROL_TOKEN
    assert token, "AGENT_NODE_CONTROL_TOKEN must be configured for internal-surface regression tests"
    return {"Authorization": f"Bearer {token}"}


def _assert_proxy_error(response, status_code: int, error_code: str) -> None:
    assert response.status_code == status_code, response.get_data(as_text=True)
    body = response.get_json()
    assert body == {"type": "error", "error": {"type": error_code, "message": error_code}}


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
    suffix = uuid4().hex[:8]
    with _CACHED_APP.app_context(), session_factory.create_session() as session:
        tenant = Tenant(name=f"e1-reg-owner-{suffix}", status="normal")
        account = Account(email=f"e1-reg-owner-{suffix}@example.com", name=f"e1-reg-owner-{suffix}")
        account.status = AccountStatus.ACTIVE
        account.initialized_at = naive_utc_now()
        session.add_all([tenant, account])
        session.flush()
        session.add(TenantAccountJoin(tenant_id=tenant.id, account_id=account.id, role=TenantAccountRole.OWNER))
        session.commit()
    yield account
    # targeted cleanup (never table-wide deletes: this suite may run on a shared dev DB)
    with _CACHED_APP.app_context(), session_factory.create_session() as session:
        session.execute(delete(TenantAccountJoin).where(TenantAccountJoin.account_id == account.id))
        session.execute(delete(Account).where(Account.id == account.id))
        session.execute(delete(Tenant).where(Tenant.id == tenant.id))
        session.commit()


@pytest.fixture
def owner_caller(test_client: FlaskClient, owner_account) -> ConsoleCaller:
    return ConsoleCaller(test_client, owner_account)


@pytest.fixture
def resource_pool() -> Generator[dict[str, list[str]], None, None]:
    created: dict[str, list[str]] = {"nodes": [], "redis_ids": []}
    yield created
    with session_factory.create_session() as session:
        if created["nodes"]:
            session.execute(delete(Node).where(Node.node_id.in_(created["nodes"])))
            session.commit()
    for rid in created["redis_ids"]:
        redis_client.delete(serialize_redis_name(f"agent:node:heartbeat:{rid}"))
        redis_client.delete(serialize_redis_name(f"agent:node:resource:{rid}"))
        redis_client.srem(serialize_redis_name("agent:node:members"), rid)


def _create_and_bind_node(
    caller: ConsoleCaller,
    resource_pool: dict[str, list[str]],
    *,
    max_apps: int | None = 10,
) -> dict[str, str]:
    """Create a logical node, simulate a live physical, bind them, then simulate
    the post-config-pull state (the node now heartbeats under its logical id)."""
    node_id = _unique_id("ln")
    physical_id = _unique_id("phys")
    resource_pool["nodes"].append(node_id)
    resource_pool["redis_ids"].extend([physical_id, node_id])
    response = caller.post(
        _MGMT,
        json={"node_id": node_id, "display_name": f"Selectable {node_id}", "max_apps": max_apps},
    )
    assert response.status_code == 201, response.get_data(as_text=True)
    _simulate_live_node_key(physical_id)
    response = caller.post(
        f"{_MGMT}/{node_id}/bind",
        json={"physical_node_id": physical_id, "internal_url": f"http://{physical_id}:9000"},
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    # After the node's next config pull (~30s), its heartbeat/resource keys move
    # to the logical id; the placement selector reads those. Simulate that state.
    _simulate_live_node_key(node_id)
    return {"node_id": node_id, "physical_id": physical_id}


# ─────────────── 内部面: bindings / tool-calls unchanged ───────────────


class TestInternalSurfaceRegression:
    def test_bindings_rejects_missing_control_token(self, test_client):
        response = test_client.get(
            f"{_SELECTOR}/bindings/{_unique_id('inst')}"
            f"?node_id={_unique_id('ln')}&app_id={uuid4()}&runtime_role=preview&generation=0"
        )
        _assert_proxy_error(response, 401, "unauthorized")

    def test_bindings_rejects_wrong_control_token(self, test_client):
        response = test_client.get(
            f"{_SELECTOR}/bindings/{_unique_id('inst')}"
            f"?node_id={_unique_id('ln')}&app_id={uuid4()}&runtime_role=preview&generation=0",
            headers={"Authorization": "Bearer not-the-token"},
        )
        _assert_proxy_error(response, 401, "unauthorized")

    def test_bindings_rejects_malformed_query_400(self, test_client):
        # generation missing → invalid_binding_request
        response = test_client.get(
            f"{_SELECTOR}/bindings/{_unique_id('inst')}?node_id={_unique_id('ln')}&app_id={uuid4()}&runtime_role=preview",
            headers=_control_headers(),
        )
        _assert_proxy_error(response, 400, "invalid_binding_request")

    def test_bindings_unknown_chain_404_runtime_model_unavailable(self, test_client):
        """A well-formed request for a nonexistent instance still returns the
        contract's 404 runtime_model_unavailable (point-query behaviour intact)."""
        response = test_client.get(
            f"{_SELECTOR}/bindings/{_unique_id('inst')}"
            f"?node_id={_unique_id('ln')}&app_id={uuid4()}&runtime_role=preview&generation=0",
            headers=_control_headers(),
        )
        _assert_proxy_error(response, 404, "runtime_model_unavailable")

    def test_tool_calls_rejects_missing_control_token(self, test_client):
        response = test_client.post(
            f"{_SELECTOR}/tool-calls",
            json={
                "app_id": str(uuid4()),
                "runtime_role": "preview",
                "provider_type": "builtin",
                "provider_id": "p",
                "tool_name": "t",
                "tool_parameters": {},
            },
        )
        _assert_proxy_error(response, 401, "unauthorized")

    def test_tool_calls_rejects_invalid_payload_400(self, test_client):
        response = test_client.post(
            f"{_SELECTOR}/tool-calls",
            json={"app_id": "x"},
            headers=_control_headers(),
        )
        _assert_proxy_error(response, 400, "invalid_tool_call_request")


# ─────────────── placement: selector + create-path validation ───────────────


class TestPlacementRegression:
    def test_selector_returns_bound_serving_enabled_node(self, owner_caller, resource_pool):
        bound = _create_and_bind_node(owner_caller, resource_pool)
        node_id = bound["node_id"]
        response = owner_caller.get(_SELECTOR)
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert "disk_min_free_gb" in body
        items = {item["node_id"]: item for item in body["nodes"]}
        assert node_id in items
        view = items[node_id]
        # wire fields unchanged; internal_url must NOT be exposed here
        assert set(view.keys()) == {
            "node_id",
            "display_name",
            "online",
            "heartbeat_alive",
            "remaining_slots",
            "disk_free_gb",
        }
        assert view["online"] is True
        assert view["heartbeat_alive"] is True
        assert view["remaining_slots"] == 10
        assert view["disk_free_gb"] == 42.0

    def test_selector_hides_unbound_node(self, owner_caller, resource_pool):
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        response = owner_caller.post(_MGMT, json={"node_id": node_id})
        assert response.status_code == 201
        items = {item["node_id"] for item in owner_caller.get(_SELECTOR).get_json()["nodes"]}
        assert node_id not in items

    def test_selector_hides_deployment_disabled_node(self, owner_caller, resource_pool):
        bound = _create_and_bind_node(owner_caller, resource_pool)
        node_id = bound["node_id"]
        # sanity: visible before the switch
        items = {item["node_id"] for item in owner_caller.get(_SELECTOR).get_json()["nodes"]}
        assert node_id in items
        off = owner_caller.post(f"{_MGMT}/{node_id}/deployment-off")
        assert off.status_code == 200, off.get_data(as_text=True)
        items = {item["node_id"] for item in owner_caller.get(_SELECTOR).get_json()["nodes"]}
        assert node_id not in items

    def test_selector_hides_admin_offlined_node(self, owner_caller, resource_pool):
        bound = _create_and_bind_node(owner_caller, resource_pool)
        node_id = bound["node_id"]
        off = owner_caller.post(f"{_MGMT}/{node_id}/offline")
        assert off.status_code == 200, off.get_data(as_text=True)
        items = {item["node_id"] for item in owner_caller.get(_SELECTOR).get_json()["nodes"]}
        assert node_id not in items

    def test_create_agent_app_requires_node_id(self, owner_caller):
        response = owner_caller.post(_CREATE_APP, json={"name": f"qa-reg-{uuid4().hex[:8]}"})
        assert response.status_code == 400, response.get_data(as_text=True)
        assert response.get_json()["code"] == "agent_node_required"

    def test_create_agent_app_unknown_node_404(self, owner_caller):
        response = owner_caller.post(
            _CREATE_APP,
            json={"name": f"qa-reg-{uuid4().hex[:8]}", "node_id": _unique_id("ln")},
        )
        assert response.status_code == 404, response.get_data(as_text=True)
        assert response.get_json()["code"] == "agent_node_not_found"

    def test_create_agent_app_unavailable_node_409(self, owner_caller, resource_pool):
        """A logical node that exists but is unbound (status=offline) is not selectable."""
        node_id = _unique_id("ln")
        resource_pool["nodes"].append(node_id)
        response = owner_caller.post(_MGMT, json={"node_id": node_id})
        assert response.status_code == 201
        response = owner_caller.post(
            _CREATE_APP,
            json={"name": f"qa-reg-{uuid4().hex[:8]}", "node_id": node_id},
        )
        assert response.status_code == 409, response.get_data(as_text=True)
        assert response.get_json()["code"] == "agent_node_not_available"

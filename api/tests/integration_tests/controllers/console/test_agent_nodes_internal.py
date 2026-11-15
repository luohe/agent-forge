"""Integration tests for the internal Node → console surface (agent-node-logical-binding §4).

Full-stack: real HTTP through the Flask test client, real MySQL via the service
layer (no unwrap, no service stubs), and real Redis — node liveness is
simulated by writing exactly the keys ``RedisRuntimeState`` reads:

- ``agent:node:heartbeat:{node_id}`` (TTL 30s)
- ``agent:node:resource:{node_id}``   (``NodeResource`` JSON, TTL 30s)
- ``agent:node:members``              (membership set)

Authentication is the shared ``AGENT_NODE_CONTROL_TOKEN`` Bearer; arrangement
for the "bound" scenarios goes through the real management surface
(``/console/api/agent-nodes/mgmt*``) with a console OWNER session.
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
from models.agent_app_instance import Node
from services.account_service import AccountService

_INTERNAL_BASE = "/console/api/agent-nodes"
_MGMT_BASE = "/console/api/agent-nodes/mgmt"

_MEMBERS_NAME = "agent:node:members"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _heartbeat_key(node_id: str) -> str:
    return serialize_redis_name(f"agent:node:heartbeat:{node_id}")


def _resource_key(node_id: str) -> str:
    return serialize_redis_name(f"agent:node:resource:{node_id}")


def _members_key() -> str:
    return serialize_redis_name(_MEMBERS_NAME)


def _simulate_physical_online(physical_node_id: str, internal_url: str, *, disk_free_gb: float = 100.0) -> None:
    """Write the same Redis state a heartbeating physical node would publish."""
    from core.agent_sdk.adapters.redis_runtime_state import NodeResource

    resource = NodeResource(
        node_id=physical_node_id,
        disk_free_pct=80.0,
        disk_free_gb=disk_free_gb,
        cpu_pct=5.0,
        mem_pct=10.0,
        internal_url=internal_url,
    )
    redis_client.setex(_heartbeat_key(physical_node_id), 30, "1")
    redis_client.setex(_resource_key(physical_node_id), 30, resource.model_dump_json())
    redis_client.sadd(_members_key(), physical_node_id)


def _cleanup_node_keys(node_id: str) -> None:
    redis_client.delete(_heartbeat_key(node_id), _resource_key(node_id))
    redis_client.srem(_members_key(), node_id)


def _console_headers(client: FlaskClient, auth_header: dict[str, str], account_id: str) -> dict[str, str]:
    """Console login headers incl. the double-submit CSRF pair (required on
    every non-OPTIONS console request by ``libs.login.login_required``).

    The cookie half is planted through the client's cookie jar — werkzeug 3.x
    test clients drop a user-supplied ``Cookie`` header.
    """
    csrf = generate_csrf_token(account_id)
    client.set_cookie("csrf_token", csrf)
    return {**auth_header, "X-CSRF-Token": csrf}


def _create_logical_node(client: FlaskClient, headers: dict[str, str], node_id: str, **extra) -> dict:
    payload = {"node_id": node_id, **extra}
    res = client.post(_MGMT_BASE, json=payload, headers=headers)
    assert res.status_code == 201, res.get_json()
    return res.get_json()


def _bind_node(
    client: FlaskClient, headers: dict[str, str], node_id: str, *, physical_node_id: str, internal_url: str
):
    return client.post(
        f"{_MGMT_BASE}/{node_id}/bind",
        json={"physical_node_id": physical_node_id, "internal_url": internal_url},
        headers=headers,
    )


def _count_nodes_by_physical(flask_app, physical_node_id: str) -> int:
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            return int(
                session.scalar(
                    select(func.count()).select_from(Node).where(Node.physical_node_id == physical_node_id)
                )
                or 0
            )


def _get_node_row(flask_app, node_id: str) -> Node | None:
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            return session.get(Node, node_id)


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
def mgmt_headers(flask_app, owner_account: SimpleNamespace, test_client: FlaskClient) -> dict[str, str]:
    """Console OWNER headers: Bearer JWT + double-submit CSRF."""
    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            account = session.get(Account, owner_account.account_id)
            assert account is not None
            token = AccountService.get_account_jwt_token(account)
    return _console_headers(test_client, {"Authorization": f"Bearer {token}"}, owner_account.account_id)


@pytest.fixture
def registry(flask_app) -> Generator[SimpleNamespace, None, None]:
    """Track rows/keys this test file creates and drop them on teardown."""

    reg = SimpleNamespace(logical_node_ids=[], physical_node_ids=[])
    yield reg

    with flask_app.app_context():
        with Session(bind=db.engine) as session:
            if reg.logical_node_ids:
                session.execute(delete(Node).where(Node.node_id.in_(reg.logical_node_ids)))
                session.commit()
    for node_id in [*reg.logical_node_ids, *reg.physical_node_ids]:
        _cleanup_node_keys(node_id)


# ---------------------------------------------------------------------------
# register
# ---------------------------------------------------------------------------


class TestInternalRegister:
    def test_register_unbound_creates_no_nodes_row(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        physical_id = f"ph-it-{uuid4().hex[:8]}"
        registry.physical_node_ids.append(physical_id)

        res = test_client.post(
            f"{_INTERNAL_BASE}/register",
            json={"physical_node_id": physical_id, "internal_url": "http://10.1.2.3:8100"},
            headers=control_headers,
        )

        assert res.status_code == 200, res.get_data(as_text=True)
        assert res.get_json() == {"bound": False}
        # Registration reversal (AC-1): an unbound physical never gets a nodes row.
        assert _count_nodes_by_physical(flask_app, physical_id) == 0

    def test_register_bound_returns_self_config_and_refreshes_attachment(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        mgmt_headers: dict[str, str],
        registry: SimpleNamespace,
        flask_app,
    ) -> None:
        node_id = f"ln-it-{uuid4().hex[:8]}"
        physical_id = f"ph-it-{uuid4().hex[:8]}"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        # Arrange a bound logical node through the real management surface.
        _create_logical_node(test_client, mgmt_headers, node_id)
        bind_url = "http://10.10.10.1:8100"
        _simulate_physical_online(physical_id, bind_url)
        bind_res = _bind_node(test_client, mgmt_headers, node_id, physical_node_id=physical_id, internal_url=bind_url)
        assert bind_res.status_code == 200, bind_res.get_data(as_text=True)

        # Simulate a physical restart reporting a new internal_url.
        refreshed_url = "http://10.10.10.9:8100"
        before = naive_utc_now()
        res = test_client.post(
            f"{_INTERNAL_BASE}/register",
            json={"physical_node_id": physical_id, "internal_url": refreshed_url},
            headers=control_headers,
        )

        assert res.status_code == 200, res.get_data(as_text=True)
        body = res.get_json()
        assert body["bound"] is True
        assert body["logical_node_id"] == node_id
        assert body["service_state"] == "serving"
        platform_config = body["platform_config"]
        assert platform_config["workspace_file_max_bytes"] == dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES
        assert platform_config["app_default_layer_size"] == dify_config.AGENT_APP_DEFAULT_LAYER_SIZE
        assert set(platform_config) == {
            "model_proxy_logical_model",
            "model_proxy_body_limit_bytes",
            "model_proxy_response_limit_bytes",
            "model_proxy_event_limit_bytes",
            "model_proxy_first_response_timeout_seconds",
            "model_proxy_stream_timeout_seconds",
            "ssrf_proxy_all_url",
            "ssrf_proxy_http_url",
            "ssrf_proxy_https_url",
            "plugin_daemon_url",
            "plugin_daemon_key",
            "plugin_daemon_timeout",
            "workspace_file_max_bytes",
            "app_default_layer_size",
        }

        # The logical row's physical attachment is refreshed (FR-2 register semantics).
        row = _get_node_row(flask_app, node_id)
        assert row is not None
        assert row.internal_url == refreshed_url
        assert row.last_seen is not None
        # MySQL DATETIME truncates to seconds — compare at second precision.
        assert row.last_seen >= before.replace(microsecond=0)

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"physical_node_id": "ph-only"},
            {"internal_url": "http://x"},
            {"physical_node_id": "p" * 256, "internal_url": "http://x"},
            {"physical_node_id": "p", "internal_url": "u" * 256},
            {"physical_node_id": "", "internal_url": "http://x"},
            {"physical_node_id": "p", "internal_url": "  "},
            ["not", "a", "dict"],
        ],
    )
    def test_register_invalid_payload_is_rejected(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        payload,
    ) -> None:
        res = test_client.post(f"{_INTERNAL_BASE}/register", json=payload, headers=control_headers)

        assert res.status_code == 400, res.get_data(as_text=True)
        assert res.get_json() == {
            "type": "error",
            "error": {"type": "invalid_register_request", "message": "invalid_register_request"},
        }

    def test_register_and_self_config_require_control_token(self, test_client: FlaskClient) -> None:
        physical_id = f"ph-it-{uuid4().hex[:8]}"
        payload = {"physical_node_id": physical_id, "internal_url": "http://10.1.2.3:8100"}

        # Missing Authorization header entirely.
        res = test_client.post(f"{_INTERNAL_BASE}/register", json=payload)
        assert res.status_code == 401
        assert res.get_json() == {"type": "error", "error": {"type": "unauthorized", "message": "unauthorized"}}

        # Wrong Bearer token.
        res = test_client.post(
            f"{_INTERNAL_BASE}/register", json=payload, headers={"Authorization": "Bearer wrong-token"}
        )
        assert res.status_code == 401
        assert res.get_json() == {"type": "error", "error": {"type": "unauthorized", "message": "unauthorized"}}

        # self-config is protected the same way.
        res = test_client.get(f"{_INTERNAL_BASE}/self-config?physical_node_id={physical_id}")
        assert res.status_code == 401
        assert res.get_json() == {"type": "error", "error": {"type": "unauthorized", "message": "unauthorized"}}


# ---------------------------------------------------------------------------
# self-config
# ---------------------------------------------------------------------------


class TestInternalSelfConfig:
    def test_self_config_unbound(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
    ) -> None:
        physical_id = f"ph-it-{uuid4().hex[:8]}"
        res = test_client.get(
            f"{_INTERNAL_BASE}/self-config?physical_node_id={physical_id}",
            headers=control_headers,
        )

        assert res.status_code == 200, res.get_data(as_text=True)
        assert res.get_json() == {"bound": False}

    def test_self_config_bound_returns_full_payload(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        mgmt_headers: dict[str, str],
        registry: SimpleNamespace,
    ) -> None:
        node_id = f"ln-it-{uuid4().hex[:8]}"
        physical_id = f"ph-it-{uuid4().hex[:8]}"
        registry.logical_node_ids.append(node_id)
        registry.physical_node_ids.append(physical_id)

        _create_logical_node(test_client, mgmt_headers, node_id)
        internal_url = "http://10.20.20.1:8100"
        _simulate_physical_online(physical_id, internal_url)
        bind_res = _bind_node(test_client, mgmt_headers, node_id, physical_node_id=physical_id, internal_url=internal_url)
        assert bind_res.status_code == 200, bind_res.get_data(as_text=True)

        res = test_client.get(
            f"{_INTERNAL_BASE}/self-config?physical_node_id={physical_id}",
            headers=control_headers,
        )

        assert res.status_code == 200, res.get_data(as_text=True)
        body = res.get_json()
        assert body["bound"] is True
        assert body["logical_node_id"] == node_id
        assert body["service_state"] == "serving"
        assert "platform_config" in body
        assert body["platform_config"]["workspace_file_max_bytes"] == dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES
        assert body["platform_config"]["model_proxy_logical_model"] == dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL

    @pytest.mark.parametrize("query", ["", "?physical_node_id=", f"?physical_node_id={'p' * 256}"])
    def test_self_config_invalid_request_is_rejected(
        self,
        test_client: FlaskClient,
        control_headers: dict[str, str],
        query: str,
    ) -> None:
        res = test_client.get(f"{_INTERNAL_BASE}/self-config{query}", headers=control_headers)

        assert res.status_code == 400, res.get_data(as_text=True)
        assert res.get_json() == {
            "type": "error",
            "error": {"type": "invalid_config_pull_request", "message": "invalid_config_pull_request"},
        }

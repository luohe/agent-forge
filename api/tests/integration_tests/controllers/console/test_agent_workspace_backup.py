"""B2 integration tests: agent-workspace-backup Console 管理面 (FR-3/FR-4/FR-7, 契约 §3).

Real Flask test client + MySQL + Redis, same self-contained bootstrap pattern as
``test_node_management.py`` (run with ``--noconftest``; the shared conftest in this
branch is stale). Node Agent calls and the JDCloud OSS bucket are mocked at the
service-module seams (``build_node_client`` / ``build_oss_storage`` /
``jdcloud_oss_configured``); auth, DB checks, key-prefix validation and error-code
mapping run for real.

Covered (任务拆解 B2 集成测试清单):
- list: 无凭证 enabled=false 分支;mock OSS 成功分支(逻辑 key / 倒序 / 过滤)
- restore: 前缀校验 400(跨 app / 跨 role 被拒);容器非 stopped → 409 container_running
- 编排: fan-out 部分成功(单失败不阻断);未绑定节点 400;无名下应用空结果
- 非 owner → 403
"""

from __future__ import annotations

import os
import pathlib
from collections.abc import Generator
from datetime import datetime
from typing import Any
from uuid import uuid4

import httpx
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

import services.agent_workspace_backup_service as backup_service
from constants import COOKIE_NAME_CSRF_TOKEN, HEADER_NAME_CSRF_TOKEN
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from libs.token import _real_cookie_name, generate_csrf_token
from models import Account, Tenant, TenantAccountJoin
from models.account import AccountStatus, TenantAccountRole
from models.agent import Agent, AgentScope, AgentSource, AgentStatus
from models.model import App
from models.agent_app_instance import (
    AgentAppInstance,
    AgentAppNodeBinding,
    AgentWorkspaceBackupSnapshot,
    AppInstanceStatus,
    Node,
    NodeStatus,
)
from services.account_service import AccountService

_MGMT = "/console/api/agent-nodes/mgmt"
_SNAPSHOT_PREFIX = "agent-workspace-backup"

NODE_INTERNAL_URL = "http://fake-node:9000"


def _snapshot_url(node_id: str, app_id: str, role: str) -> str:
    return f"{_MGMT}/{node_id}/apps/{app_id}/{role}/backup/snapshots"


def _restore_url(node_id: str, app_id: str, role: str) -> str:
    return f"{_MGMT}/{node_id}/apps/{app_id}/{role}/backup/restore"


def _backup_url(node_id: str) -> str:
    return f"{_MGMT}/{node_id}/backup"


def _latest_url(node_id: str) -> str:
    return f"{_MGMT}/{node_id}/backup/latest"


def _snapshot_key(node_id: str, app_id: str, role: str, stamp: str = "20261115-083000") -> str:
    return f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/{role}/{stamp}.tar.zst"


# ─────────────── helpers ───────────────


def _unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"


class ConsoleCaller:
    """Per-account console requester over one shared Flask test client (JWT + CSRF re-stamped)."""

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


def _assert_http_error(response, status_code: int, error_code: str) -> None:
    assert response.status_code == status_code, response.get_data(as_text=True)
    body = response.get_json()
    assert body is not None
    assert body["code"] == error_code


def _make_account(role: TenantAccountRole, *, prefix: str) -> tuple[Account, Tenant]:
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
    with _CACHED_APP.app_context(), session_factory.create_session() as session:
        session.execute(delete(TenantAccountJoin).where(TenantAccountJoin.account_id == account.id))
        session.execute(delete(Account).where(Account.id == account.id))
        session.execute(delete(Tenant).where(Tenant.id == tenant.id))
        session.commit()


def _node_http_error(status: int, code: str) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", f"{NODE_INTERNAL_URL}/workspace-backup")
    response = httpx.Response(status, json={"code": code}, request=request)
    return httpx.HTTPStatusError(code, request=request, response=response)


class _FakeOssClient:
    def __init__(self, contents: list[dict[str, Any]]) -> None:
        self._contents = contents

    def list_objects_v2(self, **request: Any) -> dict[str, Any]:
        prefix = request.get("Prefix", "")
        return {
            "Contents": [item for item in self._contents if str(item.get("Key", "")).startswith(prefix)],
            "IsTruncated": False,
        }


class _FakeOssStorage:
    def __init__(self, contents: list[dict[str, Any]], folder: str | None = "dify") -> None:
        self.bucket_name = "backup-test-bucket"
        self.folder = folder
        self.client = _FakeOssClient(contents)


class _FakeNodeClient:
    """Records every call; behaviour keyed by app_id (+ optional role)."""

    def __init__(
        self,
        *,
        snapshots: dict[tuple[str, str], Any] | None = None,
        restores: dict[tuple[str, str], Any] | None = None,
    ) -> None:
        self._snapshots = snapshots or {}
        self._restores = restores or {}
        self.snapshot_calls: list[RuntimeInstanceKey] = []
        self.restore_calls: list[tuple[RuntimeInstanceKey, str]] = []

    def snapshot_workspace_backup(self, key: RuntimeInstanceKey) -> dict[str, Any]:
        self.snapshot_calls.append(key)
        outcome = self._snapshots.get((key.app_id, key.role.value))
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, dict):
            return outcome
        return {
            "snapshot_key": _snapshot_key("ignored", key.app_id, key.role.value),
            "size_bytes": 123,
            "time": "2026-11-15T08:30:00Z",
        }

    def restore_workspace_backup(self, key: RuntimeInstanceKey, *, snapshot_key: str) -> dict[str, Any]:
        self.restore_calls.append((key, snapshot_key))
        outcome = self._restores.get((key.app_id, key.role.value))
        if isinstance(outcome, Exception):
            raise outcome
        if isinstance(outcome, dict):
            return outcome
        return {"restored": True}


# ─────────────── fixtures ───────────────


@pytest.fixture(scope="module")
def test_client() -> Generator[FlaskClient, None, None]:
    with _CACHED_APP.test_client() as client:
        yield client


@pytest.fixture(scope="module")
def owner_account() -> Generator[Account, None, None]:
    account, tenant = _make_account(TenantAccountRole.OWNER, prefix="bk-owner")
    yield account
    _drop_account(account, tenant)


@pytest.fixture(scope="module")
def non_owner_account() -> Generator[Account, None, None]:
    account, tenant = _make_account(TenantAccountRole.NORMAL, prefix="bk-member")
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
    """Rollback ledger: remove exactly the rows this test created."""
    created: dict[str, list[str]] = {"nodes": [], "apps": []}
    yield created
    with session_factory.create_session() as session:
        if created["apps"]:
            session.execute(delete(AgentAppInstance).where(AgentAppInstance.app_id.in_(created["apps"])))
            session.execute(delete(AgentAppNodeBinding).where(AgentAppNodeBinding.app_id.in_(created["apps"])))
            # 活应用 fixture 带 backing roster Agent 行(app_id = app.id)。
            session.execute(delete(Agent).where(Agent.app_id.in_(created["apps"])))
        for app_id in created["apps"]:
            app = session.get(App, app_id)
            if app is not None:
                session.delete(app)
        if created["nodes"]:
            # Defensive: sweep bindings pointing at test nodes a failing test may have left.
            session.execute(delete(AgentAppNodeBinding).where(AgentAppNodeBinding.node_id.in_(created["nodes"])))
            session.execute(delete(AgentAppInstance).where(AgentAppInstance.node_id.in_(created["nodes"])))
            session.execute(
                delete(AgentWorkspaceBackupSnapshot).where(AgentWorkspaceBackupSnapshot.node_id.in_(created["nodes"]))
            )
            session.execute(delete(Node).where(Node.node_id.in_(created["nodes"])))
        session.commit()


def _create_node_row(resource_pool: dict[str, list[str]], *, bound: bool = True) -> str:
    node_id = _unique_id("ln")
    physical_id = _unique_id("phys") if bound else None
    with session_factory.create_session() as session:
        session.add(
            Node(
                node_id=node_id,
                physical_node_id=physical_id,
                internal_url=NODE_INTERNAL_URL if bound else None,
                status=NodeStatus.ONLINE if bound else NodeStatus.OFFLINE,
            )
        )
        session.commit()
    resource_pool["nodes"].append(node_id)
    return node_id


def _bind_app(resource_pool: dict[str, list[str]], *, node_id: str, app_id: str | None = None) -> str:
    app_id = app_id or str(uuid4())
    with session_factory.create_session() as session:
        session.add(AgentAppNodeBinding(app_id=app_id, tenant_id=str(uuid4()), node_id=node_id))
        session.commit()
    resource_pool["apps"].append(app_id)
    return app_id


def _bind_live_app(resource_pool: dict[str, list[str]], *, node_id: str) -> str:
    """Create a *live* agent app on the node: App 行 + roster AGENT_APP ACTIVE 的 backing Agent。

    ``backup_node`` 经 ``list_node_apps`` 只备份存活应用(app 存在 + roster agent ACTIVE),
    所以 fan-out 测试必须用真 App+Agent fixture,否则会被存活过滤掉、结果为空。
    """
    with session_factory.create_session() as session:
        app = App(
            tenant_id=str(uuid4()),
            name=f"bk-{uuid4().hex[:8]}",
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
        app_id = app.id
    resource_pool["apps"].append(app_id)
    return app_id


def _create_instance(*, node_id: str, app_id: str, role: RuntimeRole, status: AppInstanceStatus) -> None:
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


# ─────────────── permission gate ───────────────


class TestBackupPermissions:
    def test_non_owner_forbidden_on_all_three_endpoints(
        self, owner_caller, non_owner_caller, resource_pool, monkeypatch
    ):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        key = _snapshot_key(node_id, app_id, "preview")

        # Owner sanity: the same endpoints answer for the owner.
        assert owner_caller.get(_snapshot_url(node_id, app_id, "preview")).status_code == 200

        assert non_owner_caller.get(_snapshot_url(node_id, app_id, "preview")).status_code == 403
        assert (
            non_owner_caller.post(
                _restore_url(node_id, app_id, "preview"),
                json={"snapshot_key": key},
            ).status_code
            == 403
        )
        assert non_owner_caller.post(_backup_url(node_id)).status_code == 403

    def test_owner_operates_cross_tenant_no_tenant_filter(self, owner_caller, resource_pool, monkeypatch):
        """决策 ADR：备份面继承节点管理 OWNER 跨租户信任模型,不按租户过滤。

        ``_bind_app``/``_create_instance`` 落的是随机 tenant_id(与 OWNER 所属租户不同),
        OWNER 仍可列快照 / 一键备份——不得要求 current_tenant_id == app.tenant_id。
        """
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: _FakeNodeClient())

        assert owner_caller.get(_snapshot_url(node_id, app_id, "preview")).status_code == 200
        backup = owner_caller.post(_backup_url(node_id))
        assert backup.status_code == 200, backup.get_data(as_text=True)
        assert backup.get_json()["results"][0]["app_id"] == app_id


# ─────────────── §3.1 快照列表 ───────────────


class TestListSnapshots:
    def test_enabled_false_without_oss_credentials(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"enabled": False, "snapshots": []}

    def test_list_returns_logical_keys_sorted_desc(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: True)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        other_app = _bind_app(resource_pool, node_id=node_id)
        physical = lambda logical: f"dify/{logical}"  # noqa: E731
        fake_storage = _FakeOssStorage(
            [
                {"Key": physical(_snapshot_key(node_id, app_id, "preview", "20261115-073000")), "Size": 10},
                {"Key": physical(_snapshot_key(node_id, app_id, "preview", "20261115-083000")), "Size": 20},
                # 非快照文件、其它 role、其它 app、缺 folder 前缀的对象都不应进列表
                {"Key": physical(f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/preview/notes.txt"), "Size": 1},
                {"Key": physical(_snapshot_key(node_id, app_id, "published", "20261115-090000")), "Size": 30},
                {"Key": physical(_snapshot_key(node_id, other_app, "preview", "20261115-090000")), "Size": 40},
            ]
        )
        monkeypatch.setattr(backup_service, "build_oss_storage", lambda: fake_storage)

        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert body["enabled"] is True
        assert body["snapshots"] == [
            {
                "snapshot_key": _snapshot_key(node_id, app_id, "preview", "20261115-083000"),
                "time": "2026-11-15T08:30:00Z",
                "size_bytes": 20,
            },
            {
                "snapshot_key": _snapshot_key(node_id, app_id, "preview", "20261115-073000"),
                "time": "2026-11-15T07:30:00Z",
                "size_bytes": 10,
            },
        ]

    def test_list_succeeds_when_app_not_bound_to_node(self, owner_caller, resource_pool, monkeypatch):
        """决策 D4: 列表不要求 app 当前仍绑定该节点(解绑/删 app 后仍可按历史列出)。"""
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        other_node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=other_node_id)
        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"enabled": False, "snapshots": []}

    def test_list_reads_ledger_without_oss_credentials(self, owner_caller, resource_pool, monkeypatch):
        """决策 D4: 无 OSS 凭证时仍从账本返回历史快照(enabled=false 但 snapshots 非空)。"""
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        with session_factory.create_session() as session:
            session.add(
                AgentWorkspaceBackupSnapshot(
                    node_id=node_id,
                    app_id=app_id,
                    runtime_role=RuntimeRole.PREVIEW,
                    snapshot_key=_snapshot_key(node_id, app_id, "preview", "20261115-073000"),
                    size_bytes=11,
                    taken_at=naive_utc_now(),
                )
            )
            session.commit()

        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert body["enabled"] is False
        assert len(body["snapshots"]) == 1
        assert body["snapshots"][0]["snapshot_key"] == _snapshot_key(node_id, app_id, "preview", "20261115-073000")
        assert body["snapshots"][0]["size_bytes"] == 11

    def test_list_prunes_stale_ledger_rows_missing_from_oss(self, owner_caller, resource_pool, monkeypatch):
        """CR #5 自愈合: OSS 列举成功后,账本里对象已不存在的行被过滤并从账本删除。"""
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: True)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        live_key = _snapshot_key(node_id, app_id, "preview", "20261115-083000")
        stale_key = _snapshot_key(node_id, app_id, "preview", "20261115-073000")
        with session_factory.create_session() as session:
            session.add_all(
                [
                    AgentWorkspaceBackupSnapshot(
                        node_id=node_id,
                        app_id=app_id,
                        runtime_role=RuntimeRole.PREVIEW,
                        snapshot_key=live_key,
                        size_bytes=20,
                        taken_at=naive_utc_now(),
                    ),
                    AgentWorkspaceBackupSnapshot(
                        node_id=node_id,
                        app_id=app_id,
                        runtime_role=RuntimeRole.PREVIEW,
                        snapshot_key=stale_key,
                        size_bytes=10,
                        taken_at=naive_utc_now(),
                    ),
                ]
            )
            session.commit()
        # OSS 只剩 live 对象(stale 已被节点周期清扫删除);账本的不该再出现。
        fake_storage = _FakeOssStorage([{"Key": f"dify/{live_key}", "Size": 20}])
        monkeypatch.setattr(backup_service, "build_oss_storage", lambda: fake_storage)

        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        keys = [entry["snapshot_key"] for entry in response.get_json()["snapshots"]]
        assert keys == [live_key]

        with session_factory.create_session() as session:
            remaining = list(
                session.scalars(
                    select(AgentWorkspaceBackupSnapshot.snapshot_key).where(
                        AgentWorkspaceBackupSnapshot.node_id == node_id
                    )
                )
            )
        assert remaining == [live_key]

    def test_list_oss_failure_keeps_ledger_rows(self, owner_caller, resource_pool, monkeypatch):
        """CR #5 安全闸: OSS 列举失败(瞬断)时不得把账本行误判为陈旧删除。"""
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: True)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        ledger_key = _snapshot_key(node_id, app_id, "preview", "20261115-073000")
        with session_factory.create_session() as session:
            session.add(
                AgentWorkspaceBackupSnapshot(
                    node_id=node_id,
                    app_id=app_id,
                    runtime_role=RuntimeRole.PREVIEW,
                    snapshot_key=ledger_key,
                    size_bytes=11,
                    taken_at=naive_utc_now(),
                )
            )
            session.commit()

        class _OssListingBoom:
            bucket_name = "b"
            folder = "dify"

            @property
            def client(self):
                raise RuntimeError("oss unreachable")

        monkeypatch.setattr(backup_service, "build_oss_storage", lambda: _OssListingBoom())

        response = owner_caller.get(_snapshot_url(node_id, app_id, "preview"))
        assert response.status_code == 200, response.get_data(as_text=True)
        assert [entry["snapshot_key"] for entry in response.get_json()["snapshots"]] == [ledger_key]

        with session_factory.create_session() as session:
            remaining = list(
                session.scalars(
                    select(AgentWorkspaceBackupSnapshot.snapshot_key).where(
                        AgentWorkspaceBackupSnapshot.node_id == node_id
                    )
                )
            )
        assert remaining == [ledger_key]

    def test_list_unknown_node_404(self, owner_caller, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        response = owner_caller.get(_snapshot_url(_unique_id("ln"), str(uuid4()), "preview"))
        _assert_http_error(response, 404, "node_not_found")

    def test_list_invalid_role_400(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        response = owner_caller.get(_snapshot_url(node_id, app_id, "sideways"))
        _assert_http_error(response, 400, "invalid_node_request")


# ─────────────── §3.4 节点最近备份摘要 ───────────────


class TestBackupLatest:
    def test_latest_aggregates_ledger(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        with session_factory.create_session() as session:
            session.add_all(
                [
                    AgentWorkspaceBackupSnapshot(
                        node_id=node_id,
                        app_id=app_id,
                        runtime_role=RuntimeRole.PREVIEW,
                        snapshot_key=_snapshot_key(node_id, app_id, "preview", "20261115-073000"),
                        size_bytes=1,
                        taken_at=naive_utc_now(),
                    ),
                    AgentWorkspaceBackupSnapshot(
                        node_id=node_id,
                        app_id=app_id,
                        runtime_role=RuntimeRole.PUBLISHED,
                        snapshot_key=_snapshot_key(node_id, app_id, "published", "20261115-083000"),
                        size_bytes=2,
                        taken_at=naive_utc_now(),
                    ),
                ]
            )
            session.commit()

        response = owner_caller.get(_latest_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert body["enabled"] is False
        assert body["latest"] is not None
        assert body["latest"]["count"] == 2

    def test_latest_null_without_ledger_rows(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: False)
        node_id = _create_node_row(resource_pool)
        response = owner_caller.get(_latest_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"enabled": False, "latest": None}

    def test_latest_merges_periodic_oss_snapshots(self, owner_caller, resource_pool, monkeypatch):
        """周期 sweep 快照(不落账本)也算「最近备份」: 时间取两侧最新, 份数是 key 去重并集。"""
        monkeypatch.setattr(backup_service, "jdcloud_oss_configured", lambda: True)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        with session_factory.create_session() as session:
            session.add(
                AgentWorkspaceBackupSnapshot(
                    node_id=node_id,
                    app_id=app_id,
                    runtime_role=RuntimeRole.PREVIEW,
                    snapshot_key=_snapshot_key(node_id, app_id, "preview", "20261115-073000"),
                    size_bytes=1,
                    taken_at=datetime(2026, 11, 15, 7, 30),
                )
            )
            session.commit()
        # ledger 行取一个过去时点(07:30); OSS 上还有一个 ledger 没有的周期快照(08:30, 更新)
        periodic_key = _snapshot_key(node_id, app_id, "preview", "20261115-083000")
        fake_storage = _FakeOssStorage([{"Key": f"dify/{periodic_key}", "Size": 99}])
        monkeypatch.setattr(backup_service, "build_oss_storage", lambda: fake_storage)

        response = owner_caller.get(_latest_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        body = response.get_json()
        assert body["enabled"] is True
        assert body["latest"] == {"time": "2026-11-15T08:30:00Z", "count": 2}


# ─────────────── §3.2 手动恢复 ───────────────


class TestRestore:
    def _fake_client(self, monkeypatch, **kwargs) -> _FakeNodeClient:
        client = _FakeNodeClient(**kwargs)
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)
        return client

    def test_cross_app_and_cross_role_keys_rejected(self, owner_caller, resource_pool):
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        url = _restore_url(node_id, app_id, "preview")
        valid = _snapshot_key(node_id, app_id, "preview")
        invalid_keys = [
            _snapshot_key(node_id, str(uuid4()), "preview"),  # 跨 app
            _snapshot_key(node_id, app_id, "published"),  # 跨 role
            _snapshot_key(_unique_id("ln"), app_id, "preview"),  # 跨节点
            f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/preview/",  # 前缀即全文,无文件名
            f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/preview/083000.tar",  # 错误后缀
            f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/preview/nested/20261115-083000.tar.zst",  # 嵌套路径
        ]
        for bad_key in invalid_keys:
            response = owner_caller.post(url, json={"snapshot_key": bad_key})
            _assert_http_error(response, 400, "invalid_snapshot_key")
        # 同一前缀下的合法 key 不因前缀校验被拒(后续链路另测)
        assert valid.startswith(f"{_SNAPSHOT_PREFIX}/{node_id}/{app_id}/preview/")

    def test_container_not_stopped_conflicts(self, owner_caller, resource_pool, monkeypatch):
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.RUNNING)
        client = self._fake_client(monkeypatch)
        response = owner_caller.post(
            _restore_url(node_id, app_id, "preview"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "preview")},
        )
        _assert_http_error(response, 409, "container_running")
        assert client.restore_calls == [], "container_running 必须在 DB 层快速拒绝,不得触达节点"

    def test_unavailable_instance_restorable_after_rebind(self, owner_caller, resource_pool, monkeypatch):
        """换机重绑后实例是 UNAVAILABLE(无容器), 恢复不得被「容器运行中」误拦。"""
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.UNAVAILABLE)
        client = self._fake_client(monkeypatch)
        response = owner_caller.post(
            _restore_url(node_id, app_id, "preview"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "preview")},
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"restored": True}
        assert len(client.restore_calls) == 1

    def test_stopped_instance_key_scheme_other_role_not_blocked(self, owner_caller, resource_pool, monkeypatch):
        # preview 实例 RUNNING 不影响 published 恢复(AC-4 两态物理隔离)
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.RUNNING)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PUBLISHED, status=AppInstanceStatus.STOPPED)
        self._fake_client(monkeypatch)
        response = owner_caller.post(
            _restore_url(node_id, app_id, "published"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "published")},
        )
        assert response.status_code == 200, response.get_data(as_text=True)

    def test_restore_success_passes_through_node_result(self, owner_caller, resource_pool, monkeypatch):
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        key = _snapshot_key(node_id, app_id, "preview")
        client = self._fake_client(
            monkeypatch,
            restores={(app_id, "preview"): {"restored": True}},
        )
        response = owner_caller.post(_restore_url(node_id, app_id, "preview"), json={"snapshot_key": key})
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"restored": True}
        assert len(client.restore_calls) == 1
        called_key, called_snapshot = client.restore_calls[0]
        assert (called_key.app_id, called_key.role) == (app_id, RuntimeRole.PREVIEW)
        assert called_snapshot == key

    def test_stopped_row_absent_still_restorable(self, owner_caller, resource_pool, monkeypatch):
        # 无实例行(从未 provision / 已清理)按"无在跑容器"放行,节点做权威校验
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        self._fake_client(monkeypatch)
        response = owner_caller.post(
            _restore_url(node_id, app_id, "preview"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "preview")},
        )
        assert response.status_code == 200, response.get_data(as_text=True)

    def test_node_error_codes_map_unchanged(self, owner_caller, resource_pool, monkeypatch):
        node_id = _create_node_row(resource_pool)
        app_id = _bind_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        client = self._fake_client(monkeypatch)
        url = _restore_url(node_id, app_id, "preview")
        body = {"snapshot_key": _snapshot_key(node_id, app_id, "preview")}
        for node_status, node_code, http_status in (
            (409, "restore_in_progress", 409),
            (409, "container_running", 409),
            (404, "snapshot_not_found", 404),
            (503, "backup_not_enabled", 503),
        ):
            client._restores[(app_id, "preview")] = _node_http_error(node_status, node_code)
            _assert_http_error(owner_caller.post(url, json=body), http_status, node_code)
        # 未知状态/无 code → node_backup_failed
        client._restores[(app_id, "preview")] = _node_http_error(500, "restore_io_error")
        _assert_http_error(owner_caller.post(url, json=body), 502, "node_backup_failed")

    def test_unbound_node_400(self, owner_caller, resource_pool):
        node_id = _create_node_row(resource_pool, bound=False)
        app_id = _bind_app(resource_pool, node_id=node_id)
        response = owner_caller.post(
            _restore_url(node_id, app_id, "preview"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "preview")},
        )
        _assert_http_error(response, 400, "node_not_bound")

    def test_app_not_bound_400(self, owner_caller, resource_pool, monkeypatch):
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: _FakeNodeClient())
        node_id = _create_node_row(resource_pool)
        app_id = str(uuid4())  # 无 binding 行
        response = owner_caller.post(
            _restore_url(node_id, app_id, "preview"),
            json={"snapshot_key": _snapshot_key(node_id, app_id, "preview")},
        )
        _assert_http_error(response, 400, "invalid_app_binding")


# ─────────────── §3.3 节点级一键备份 ───────────────


class TestBackupNode:
    def test_fanout_partial_success_never_aborts(self, owner_caller, resource_pool, monkeypatch):
        node_id = _create_node_row(resource_pool)
        app1 = _bind_live_app(resource_pool, node_id=node_id)
        app2 = _bind_live_app(resource_pool, node_id=node_id)
        for app_id in (app1, app2):
            for role in (RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED):
                _create_instance(node_id=node_id, app_id=app_id, role=role, status=AppInstanceStatus.STOPPED)
        client = _FakeNodeClient(
            snapshots={
                (app1, "preview"): {
                    "snapshot_key": _snapshot_key(node_id, app1, "preview"),
                    "size_bytes": 777,
                    "time": "2026-11-15T08:30:00Z",
                },
                (app1, "published"): _node_http_error(409, "backup_in_progress"),
                (app2, "published"): httpx.ConnectError("connection refused"),
            }
        )
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        results = {(entry["app_id"], entry["runtime_role"]): entry for entry in response.get_json()["results"]}
        # 每个已 provision 的 (app, role) 恰好一条
        assert set(results) == {
            (app1, "preview"),
            (app1, "published"),
            (app2, "preview"),
            (app2, "published"),
        }
        assert len(client.snapshot_calls) == 4

        ok = results[(app1, "preview")]
        assert ok["snapshot_key"] == _snapshot_key(node_id, app1, "preview")
        assert ok["size_bytes"] == 777
        assert ok["time"] == "2026-11-15T08:30:00Z"
        assert ok["error_code"] is None

        in_progress = results[(app1, "published")]
        assert in_progress["error_code"] == "backup_in_progress"
        assert in_progress["snapshot_key"] is None
        assert in_progress["error_message"]

        defaulted = results[(app2, "preview")]
        assert defaulted["snapshot_key"] is not None
        assert defaulted["error_code"] is None

        unreachable = results[(app2, "published")]
        assert unreachable["error_code"] == "node_backup_failed"

    def test_fanout_backup_too_large_maps_stable_code(self, owner_caller, resource_pool, monkeypatch):
        """Q5: 节点 409 backup_too_large 逐条透传为稳定错误码(部分成功, 不中断其余)。"""
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        client = _FakeNodeClient(snapshots={(app_id, "preview"): _node_http_error(409, "backup_too_large")})
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        entry = response.get_json()["results"][0]
        assert entry["error_code"] == "backup_too_large"
        assert entry["snapshot_key"] is None

    def test_fanout_skips_role_without_instance(self, owner_caller, resource_pool, monkeypatch):
        # app 绑定但某 role 从未 provision(无 AgentAppInstance 行)→ 不 fan-out、不报噪音 error
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        client = _FakeNodeClient()
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        results = response.get_json()["results"]
        assert [(entry["app_id"], entry["runtime_role"]) for entry in results] == [(app_id, "preview")]
        assert len(client.snapshot_calls) == 1
        assert results[0]["error_code"] is None

    def test_fanout_success_not_duplicated_and_empty_skipped(self, owner_caller, resource_pool, monkeypatch):
        """回归 f08d264a 双 append: 成功角色重复进 results、empty 角色裸行进 results(前端渲染「失败」)。"""
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        for role in (RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED):
            _create_instance(node_id=node_id, app_id=app_id, role=role, status=AppInstanceStatus.STOPPED)
        client = _FakeNodeClient(
            snapshots={
                (app_id, "preview"): {
                    "snapshot_key": _snapshot_key(node_id, app_id, "preview"),
                    "size_bytes": 321,
                    "time": "2026-11-15T08:30:00Z",
                },
                (app_id, "published"): {"empty": True},
            }
        )
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        results = response.get_json()["results"]
        # 成功恰好一条(不重复)、empty 一条都不进(不裸行)
        assert len(results) == 1
        assert results[0]["app_id"] == app_id
        assert results[0]["runtime_role"] == "preview"
        assert results[0]["snapshot_key"] == _snapshot_key(node_id, app_id, "preview")
        assert results[0]["error_code"] is None

    def test_unbound_node_400(self, owner_caller, resource_pool):
        node_id = _create_node_row(resource_pool, bound=False)
        _bind_app(resource_pool, node_id=node_id)
        response = owner_caller.post(_backup_url(node_id))
        _assert_http_error(response, 400, "node_not_bound")

    def test_bound_node_without_apps_empty_results(self, owner_caller, resource_pool, monkeypatch):
        def _unexpected_client(url: str):
            raise AssertionError("无名下应用时不应构造/调用节点客户端")

        monkeypatch.setattr(backup_service, "build_node_client", _unexpected_client)
        node_id = _create_node_row(resource_pool)
        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_json() == {"results": []}

    def test_backup_node_writes_ledger_rows(self, owner_caller, resource_pool, monkeypatch):
        """决策 D4: 只有成功快照落账本;失败(backup_in_progress)不落。"""
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        for role in (RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED):
            _create_instance(node_id=node_id, app_id=app_id, role=role, status=AppInstanceStatus.STOPPED)
        client = _FakeNodeClient(
            snapshots={
                (app_id, "preview"): {
                    "snapshot_key": _snapshot_key(node_id, app_id, "preview"),
                    "size_bytes": 555,
                    "time": "2026-11-15T08:30:00Z",
                },
                (app_id, "published"): _node_http_error(409, "backup_in_progress"),
            }
        )
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        response = owner_caller.post(_backup_url(node_id))
        assert response.status_code == 200, response.get_data(as_text=True)

        with session_factory.create_session() as session:
            rows = list(
                session.scalars(
                    select(AgentWorkspaceBackupSnapshot).where(AgentWorkspaceBackupSnapshot.node_id == node_id)
                )
            )
        assert len(rows) == 1
        assert rows[0].snapshot_key == _snapshot_key(node_id, app_id, "preview")
        assert rows[0].size_bytes == 555

    def test_backup_node_duplicate_snapshot_key_is_idempotent(self, owner_caller, resource_pool, monkeypatch):
        """CR #6: 同秒同 key 重复备份不再 500——去重后跳过,fan-out 结果照常返回,账本仍只一行。"""
        node_id = _create_node_row(resource_pool)
        app_id = _bind_live_app(resource_pool, node_id=node_id)
        _create_instance(node_id=node_id, app_id=app_id, role=RuntimeRole.PREVIEW, status=AppInstanceStatus.STOPPED)
        fixed_key = _snapshot_key(node_id, app_id, "preview")
        client = _FakeNodeClient(
            snapshots={
                (app_id, "preview"): {
                    "snapshot_key": fixed_key,
                    "size_bytes": 555,
                    "time": "2026-11-15T08:30:00Z",
                },
            }
        )
        monkeypatch.setattr(backup_service, "build_node_client", lambda url: client)

        first = owner_caller.post(_backup_url(node_id))
        assert first.status_code == 200, first.get_data(as_text=True)
        second = owner_caller.post(_backup_url(node_id))
        assert second.status_code == 200, second.get_data(as_text=True)
        assert second.get_json()["results"][0]["snapshot_key"] == fixed_key

        with session_factory.create_session() as session:
            rows = list(
                session.scalars(
                    select(AgentWorkspaceBackupSnapshot).where(AgentWorkspaceBackupSnapshot.node_id == node_id)
                )
            )
        assert len(rows) == 1
        assert rows[0].snapshot_key == fixed_key

    def test_unknown_node_404(self, owner_caller):
        response = owner_caller.post(_backup_url(_unique_id("ln")))
        _assert_http_error(response, 404, "node_not_found")

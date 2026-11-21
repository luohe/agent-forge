"""HTTP contract tests for the node workspace-backup routes (contract §2.1/§2.2).

Drives the real aiohttp app with the real WorkspaceBackupService backed by the
in-memory FakeSnapshotOSS — only the boto3 layer is faked — so packing,
repair, swap, locking and the error-code mapping are all exercised end to end.
"""

from __future__ import annotations

import asyncio
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer

import core.agent_sdk.node.workspace_backup.scheduler as scheduler_mod
from core.agent_sdk.adapters.docker_app_runtime import RunnerTokenStore
from core.agent_sdk.application.contracts import RuntimeStatus
from core.agent_sdk.node.http_surface import create_node_app
from core.agent_sdk.node.self_config import NodeSelfConfig
from core.agent_sdk.node.workspace_backup.scheduler import WorkspaceBackupService

from .workspace_backup_testkit import FakeSnapshotOSS, make_archive, write_app_tree

_CONTROL_TOKEN = "test-control-token"
_SNAPSHOT_URL = "/nodes/apps/app-1/roles/preview/workspace-backup/snapshot"
_RESTORE_URL = "/nodes/apps/app-1/roles/preview/workspace-backup/restore"
_SNAPSHOT_KEY = "agent-workspace-backup/node-1/app-1/preview/20261115-083000.tar.zst"


class _FakeManager:
    def __init__(self, running: bool = False) -> None:
        self.running = running

    async def ensure(self, key, instance_id, node_id, data_path, generation, runtime_env=None):
        raise NotImplementedError

    async def destroy(self, key, *, instance_id=None, generation=None):
        return None

    async def data_path(self, key, *, instance_id, generation):
        return None

    async def self_check(self, key):
        if self.running:
            return RuntimeStatus(runtime_id="cid-1", running=True)
        return None

    async def stop(self, key):
        self.running = False


class _FakeProxy:
    pass


class _SlowPutOSS(FakeSnapshotOSS):
    def __init__(self, objects=None):
        super().__init__(objects)
        self.started = threading.Event()
        self.proceed = threading.Event()

    def put_snapshot(self, logical_key, local_path, progress_cb=None):
        self.started.set()
        assert self.proceed.wait(timeout=30)
        super().put_snapshot(logical_key, local_path)


def _make_service(tmp_path, factory_oss) -> WorkspaceBackupService:
    holder = NodeSelfConfig(physical_node_id="phys-1", internal_url="http://127.0.0.1:8100")
    holder.apply_pull(bound=True, logical_node_id="node-1", service_state="serving", platform_config=None)
    return WorkspaceBackupService(apps_root=str(tmp_path), self_config=holder, oss_factory=lambda: factory_oss)


def _make_app(tmp_path, service=None, running=False):
    return create_node_app(
        node_id="node-1",
        container_manager=_FakeManager(running=running),
        runner_proxy=_FakeProxy(),
        file_store_factory=lambda key, data_path: None,
        apps_root=str(tmp_path),
        control_token=_CONTROL_TOKEN,
        runner_tokens=RunnerTokenStore(),
        workspace_backup_service=service,
    )


async def _post(client: TestClient, url: str, json_body=None):
    return await client.post(url, json=json_body, headers={"Authorization": f"Bearer {_CONTROL_TOKEN}"})


@pytest.fixture(autouse=True)
def _enabled_and_creds(monkeypatch):
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        True,
        raising=False,
    )
    monkeypatch.setattr(scheduler_mod, "oss_credentials_present", lambda config=None: True)


def test_snapshot_success_returns_contract_fields(tmp_path) -> None:
    async def run() -> None:
        fake = FakeSnapshotOSS()
        service = _make_service(tmp_path, fake)
        write_app_tree(
            tmp_path / "preview" / "app-1",
            {"workspace/a.txt": b"hello", "claude/s.jsonl": b'{"ok":1}\n', "attachments/x": b"skip-me"},
        )
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _SNAPSHOT_URL)
            assert response.status == 200
            body = await response.json()
            assert body["snapshot_key"].startswith("agent-workspace-backup/node-1/app-1/preview/")
            assert body["snapshot_key"].endswith(".tar.zst")
            assert body["size_bytes"] == len(fake.store[body["snapshot_key"]])
            assert body["time"].endswith("Z")
        finally:
            await client.close()

    asyncio.run(run())


def test_snapshot_without_service_returns_backup_not_enabled(tmp_path) -> None:
    async def run() -> None:
        client = TestClient(TestServer(_make_app(tmp_path, service=None)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _SNAPSHOT_URL)
            assert response.status == 503
            assert (await response.json())["code"] == "backup_not_enabled"
        finally:
            await client.close()

    asyncio.run(run())


def test_snapshot_disabled_switch_returns_backup_not_enabled(tmp_path, monkeypatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(
            "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
            False,
            raising=False,
        )
        service = _make_service(tmp_path, FakeSnapshotOSS())
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _SNAPSHOT_URL)
            assert response.status == 503
            assert (await response.json())["code"] == "backup_not_enabled"
        finally:
            await client.close()

    asyncio.run(run())


def test_snapshot_without_data_returns_empty_200(tmp_path) -> None:
    """published/从未产生会话: workspace+claude 都不在 → 200 {empty:true},不算错误。"""
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS())
        (tmp_path / "preview" / "app-1").mkdir(parents=True)
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _SNAPSHOT_URL)
            assert response.status == 200
            assert (await response.json()) == {"empty": True}
        finally:
            await client.close()

    asyncio.run(run())


def test_snapshot_too_large_returns_409(tmp_path, monkeypatch) -> None:
    """Q5: workspace 超过容量闸 → 409 backup_too_large(稳定错误码 + JSON 契约)。"""
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS())
        # 写一个超过闸值的大 workspace 文件
        write_app_tree(tmp_path / "preview" / "app-1", {"workspace/big.bin": b"x" * 4096})
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _SNAPSHOT_URL)
            assert response.status == 409
            assert (await response.json())["code"] == "backup_too_large"
        finally:
            await client.close()

    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_MAX_BYTES",
        1024,
        raising=False,
    )
    asyncio.run(run())


def test_snapshot_in_progress_returns_409(tmp_path) -> None:
    async def run() -> None:
        fake = _SlowPutOSS()
        service = _make_service(tmp_path, fake)
        write_app_tree(tmp_path / "preview" / "app-1", {"workspace/a.txt": b"hello"})
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            first = asyncio.create_task(_post(client, _SNAPSHOT_URL))
            await asyncio.to_thread(fake.started.wait, 30)
            second = await _post(client, _SNAPSHOT_URL)
            assert second.status == 409
            assert (await second.json())["code"] == "backup_in_progress"
            fake.proceed.set()
            assert (await first).status == 200
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_success_replaces_dirs_preserving_partial_tail(tmp_path) -> None:
    async def run() -> None:
        archive = make_archive(
            {
                "claude/s.jsonl": b'{"ok":1}\n{"partial',
                "workspace/new.txt": b"from-snapshot",
            }
        )
        service = _make_service(tmp_path, FakeSnapshotOSS({_SNAPSHOT_KEY: archive}))
        write_app_tree(
            tmp_path / "preview" / "app-1",
            {"claude/old.jsonl": b'{"old":1}\n', "workspace/old.txt": b"stale"},
        )
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        root = tmp_path / "preview" / "app-1"
        try:
            response = await _post(client, _RESTORE_URL, {"snapshot_key": _SNAPSHOT_KEY})
            assert response.status == 200
            body = await response.json()
            assert body == {"restored": True}
            # FR-5 修复已撤销(2026-11-19): 残缺末行原样保留
            assert (root / "claude/s.jsonl").read_bytes() == b'{"ok":1}\n{"partial'
            assert not (root / "claude/old.jsonl").exists()
            assert (root / "workspace/new.txt").read_bytes() == b"from-snapshot"
            assert not (root / "workspace/old.txt").exists()
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_container_running_returns_409(tmp_path) -> None:
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS({_SNAPSHOT_KEY: make_archive({"workspace/a": b"1"})}))
        client = TestClient(TestServer(_make_app(tmp_path, service, running=True)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _RESTORE_URL, {"snapshot_key": _SNAPSHOT_KEY})
            assert response.status == 409
            assert (await response.json())["code"] == "container_running"
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_invalid_and_cross_role_keys_return_400(tmp_path) -> None:
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS())
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            for snapshot_key in (
                "agent-workspace-backup/node-1/app-1/published/20261115-083000.tar.zst",
                "agent-workspace-backup/other-node/app-1/preview/20261115-083000.tar.zst",
                "agent-workspace-backup/node-1/app-2/preview/20261115-083000.tar.zst",
                "totally-invalid",
            ):
                response = await _post(client, _RESTORE_URL, {"snapshot_key": snapshot_key})
                assert response.status == 400, snapshot_key
                assert (await response.json())["code"] == "invalid_snapshot_key"
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_missing_body_field_returns_400(tmp_path) -> None:
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS())
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _RESTORE_URL, {"other": "x"})
            assert response.status == 400
            assert (await response.json())["code"] == "invalid_snapshot_key"
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_unknown_snapshot_returns_404(tmp_path) -> None:
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS({}))
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _RESTORE_URL, {"snapshot_key": _SNAPSHOT_KEY})
            assert response.status == 404
            assert (await response.json())["code"] == "snapshot_not_found"
        finally:
            await client.close()

    asyncio.run(run())


def test_restore_without_service_returns_backup_not_enabled(tmp_path) -> None:
    async def run() -> None:
        client = TestClient(TestServer(_make_app(tmp_path, service=None)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await _post(client, _RESTORE_URL, {"snapshot_key": _SNAPSHOT_KEY})
            assert response.status == 503
            assert (await response.json())["code"] == "backup_not_enabled"
        finally:
            await client.close()

    asyncio.run(run())


def test_backup_routes_require_control_token(tmp_path) -> None:
    async def run() -> None:
        service = _make_service(tmp_path, FakeSnapshotOSS())
        client = TestClient(TestServer(_make_app(tmp_path, service)), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            for url in (_SNAPSHOT_URL, _RESTORE_URL):
                response = await client.post(url)
                assert response.status == 401
                assert (await response.json())["code"] == "unauthorized"
        finally:
            await client.close()

    asyncio.run(run())

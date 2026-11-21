"""WorkspaceBackupService: env gating, in-flight lock, scheduler sweep."""

from __future__ import annotations

import asyncio
import threading

import pytest

import core.agent_sdk.node.workspace_backup.scheduler as scheduler_mod
from core.agent_sdk.node.self_config import NodeSelfConfig
from core.agent_sdk.node.workspace_backup.scheduler import (
    BackupConfig,
    BackupInProgressError,
    BackupNotAvailableError,
    RestoreInProgressError,
    WorkspaceBackupService,
)
from core.agent_sdk.node.workspace_backup.snapshot import BackupIOError

from .workspace_backup_testkit import FakeSnapshotOSS, write_app_tree


def _self_config(logical_node_id: str | None = "node-1") -> NodeSelfConfig:
    holder = NodeSelfConfig(physical_node_id="phys-1", internal_url="http://127.0.0.1:8100")
    if logical_node_id is not None:
        holder.apply_pull(bound=True, logical_node_id=logical_node_id, service_state="serving", platform_config=None)
    return holder


@pytest.fixture
def enabled_env(monkeypatch):
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        True,
        raising=False,
    )
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT",
        2,
        raising=False,
    )
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS",
        7,
        raising=False,
    )
    monkeypatch.setattr(scheduler_mod, "oss_credentials_present", lambda config=None: True)
    return monkeypatch


def _service(tmp_path, logical="node-1", oss=None, live=None) -> tuple[WorkspaceBackupService, FakeSnapshotOSS]:
    fake = oss or FakeSnapshotOSS()
    service = WorkspaceBackupService(
        apps_root=str(tmp_path),
        self_config=_self_config(logical),
        oss_factory=lambda: fake,
        live_targets_fetcher=None if live is None else (lambda: live),
    )
    return service, fake


def test_config_defaults(monkeypatch) -> None:
    """Reset fields to declared defaults explicitly so the test is robust against
    any local-dev api/.env that may flip AGENT_NODE_WORKSPACE_BACKUP_ENABLED=true."""
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        False,
        raising=False,
    )
    config = BackupConfig.from_dify_config()
    # defaults from AgentNodeConsoleConfig: enabled=False;一天一次;3 份;7 天;10 GiB
    assert (
        config.enabled,
        config.interval_seconds,
        config.retain_count,
        config.retention_days,
        config.max_bytes,
    ) == (
        False,
        86400,
        3,
        7,
        10 * 1024**3,
    )


def test_platform_config_parses_values_and_falls_back_on_garbage() -> None:
    config = BackupConfig.from_platform_config(
        {
            "workspace_backup_enabled": "true",
            "workspace_backup_interval_seconds": "120",
            "workspace_backup_retain_count": "junk",
            "workspace_backup_retention_days": "0",
        }
    )
    assert config.enabled is True              # "true" -> True
    assert config.interval_seconds == 120        # str number -> int
    assert config.retain_count == 3            # unparsable -> default
    assert config.retention_days == 7          # below minimum 1 -> default


def test_manual_snapshot_when_disabled_raises_not_available(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        False,
        raising=False,
    )
    service, _fake = _service(tmp_path)
    assert service.is_available() is False
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a": b"1"})

    async def run():
        with pytest.raises(BackupNotAvailableError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(root))

    asyncio.run(run())


def test_manual_snapshot_requires_bound_node(tmp_path, monkeypatch, enabled_env) -> None:
    service, _fake = _service(tmp_path, logical=None)
    assert service.is_available() is False
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a": b"1"})

    async def run():
        with pytest.raises(BackupNotAvailableError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(root))

    asyncio.run(run())


def test_manual_snapshot_runs_pack_and_retention(tmp_path, enabled_env) -> None:
    service, fake = _service(tmp_path)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello", "claude/s.jsonl": b'{"ok":1}\n'})

    async def run():
        result = await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        assert result.snapshot_key.startswith("agent-workspace-backup/node-1/app-1/preview/")
        assert result.snapshot_key in fake.store
        assert result.size_bytes == len(fake.store[result.snapshot_key])

    asyncio.run(run())


def test_in_flight_lock_blocks_second_snapshot(tmp_path, enabled_env) -> None:
    started = threading.Event()
    proceed = threading.Event()

    class _SlowOSS(FakeSnapshotOSS):
        def put_snapshot(self, logical_key, local_path, progress_cb=None):
            started.set()
            assert proceed.wait(timeout=30)
            super().put_snapshot(logical_key, local_path)

    service, _fake = _service(tmp_path, oss=_SlowOSS())
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})

    async def run():
        first = asyncio.create_task(service.snapshot(app_id="app-1", role="preview", app_root=str(root)))
        await asyncio.to_thread(started.wait, 30)
        with pytest.raises(BackupInProgressError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        proceed.set()
        await first

    asyncio.run(run())


def test_in_flight_lock_shared_between_snapshot_and_restore(tmp_path, enabled_env) -> None:
    service, fake = _service(tmp_path)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})

    async def run():
        assert service._try_acquire("app-1", "preview") is True
        with pytest.raises(BackupInProgressError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        with pytest.raises(RestoreInProgressError):
            await service.restore(
                app_id="app-1",
                role="preview",
                app_root=str(root),
                snapshot_key="agent-workspace-backup/node-1/app-1/preview/20261115-083000.tar.zst",
            )
        service._release("app-1", "preview")
        result = await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        assert result.snapshot_key in fake.store

    asyncio.run(run())


def test_sweep_skips_when_disabled(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        False,
        raising=False,
    )
    service, fake = _service(tmp_path)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})
    asyncio.run(service.run_all_once())
    assert fake.store == {}


def test_sweep_skips_when_unbound(tmp_path, enabled_env) -> None:
    service, fake = _service(tmp_path, logical=None)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})
    asyncio.run(service.run_all_once())
    assert fake.store == {}


def test_sweep_skips_when_credentials_missing(tmp_path, monkeypatch, enabled_env) -> None:
    monkeypatch.setattr(scheduler_mod, "oss_credentials_present", lambda config=None: False)
    service, fake = _service(tmp_path)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})
    asyncio.run(service.run_all_once())
    assert fake.store == {}


def test_sweep_snapshots_each_app_and_continues_after_one_failure(tmp_path, enabled_env) -> None:
    live = {("app-1", "preview"), ("app-1", "published")}
    service, fake = _service(tmp_path, live=live)
    write_app_tree(tmp_path / "preview" / "app-1", {"workspace/a.txt": b"1"})
    write_app_tree(tmp_path / "published" / "app-1", {"claude/s.jsonl": b'{"ok":1}\n'})
    (tmp_path / "preview" / "empty-app").mkdir(parents=True)  # 存活但无数据 -> snapshot 失败,不阻断其余
    live.add(("empty-app", "preview"))
    (tmp_path / "preview" / ".restore-stray").mkdir(parents=True)  # ignored hidden dir

    asyncio.run(service.run_all_once())

    keys = sorted(fake.store)
    assert len(keys) == 2
    assert any(key.startswith("agent-workspace-backup/node-1/app-1/preview/") for key in keys)
    assert any(key.startswith("agent-workspace-backup/node-1/app-1/published/") for key in keys)


def test_sweep_skips_non_live_dirs(tmp_path, enabled_env) -> None:
    """fix #2: sweep 只备份控制面认定存活的目录, 孤儿/已删目录直接被过滤, 不再重叠备份。"""
    live = {("live-app", "preview")}
    service, fake = _service(tmp_path, live=live)
    write_app_tree(tmp_path / "preview" / "live-app", {"workspace/a.txt": b"1"})
    write_app_tree(tmp_path / "preview" / "orphan-app", {"workspace/a.txt": b"dead"})

    asyncio.run(service.run_all_once())

    keys = sorted(fake.store)
    assert len(keys) == 1
    assert keys[0].startswith("agent-workspace-backup/node-1/live-app/preview/")
    assert not any("orphan-app" in k for k in keys)


def test_scheduler_starts_when_enabled_and_stops_cleanly(tmp_path, enabled_env) -> None:
    service, fake = _service(tmp_path, live={("app-1", "preview")})
    write_app_tree(tmp_path / "preview" / "app-1", {"workspace/a.txt": b"1"})

    async def run():
        await service.start_scheduler()
        assert service._scheduler_task is not None
        for _ in range(100):
            if fake.store:
                break
            await asyncio.sleep(0.02)
        assert fake.store, "startup sweep should have produced one snapshot"
        await service.stop_scheduler()
        assert service._scheduler_task is None

    asyncio.run(run())


def test_sweep_skips_when_live_targets_fetch_fails(tmp_path, enabled_env) -> None:
    """存活清单拉不到(closed 姿态)时, 本轮 sweep 完全不备份, 而不是退化成扫全部。"""
    def _fetch_raises():
        raise RuntimeError("console unreachable")

    service, fake = _service(tmp_path)
    service._live_targets_fetcher = _fetch_raises
    write_app_tree(tmp_path / "preview" / "app-1", {"workspace/a.txt": b"1"})
    asyncio.run(service.run_all_once())
    assert fake.store == {}


def test_scheduler_disabled_is_a_noop(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.scheduler.dify_config.AGENT_NODE_WORKSPACE_BACKUP_ENABLED",
        False,
        raising=False,
    )
    service, fake = _service(tmp_path)

    async def run():
        await service.start_scheduler()
        assert service._scheduler_task is None
        await service.stop_scheduler()

    asyncio.run(run())
    assert fake.store == {}


# ─────────────── CR F2: OSS 构造失败闩锁 → 时间戳冷却重试 ───────────────


def test_oss_construction_failure_fast_fails_within_cooldown(tmp_path, enabled_env) -> None:
    """Within the cooldown window a construction failure fast-fails WITHOUT re-pinging OSS."""
    calls: list[int] = []

    def _always_fail():
        calls.append(1)
        raise RuntimeError("transient blip")

    service = WorkspaceBackupService(apps_root=str(tmp_path), self_config=_self_config(), oss_factory=_always_fail)

    async def run():
        with pytest.raises(BackupIOError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(tmp_path))
        with pytest.raises(BackupIOError) as retry_error:
            await service.snapshot(app_id="app-1", role="preview", app_root=str(tmp_path))
        assert "recently failed" in str(retry_error.value)

    asyncio.run(run())
    assert len(calls) == 1  # 冷却窗内不重试构造


def test_oss_construction_retries_after_cooldown(tmp_path, enabled_env, monkeypatch) -> None:
    """After the cooldown the next attempt retries construction and self-heals (CR F2:
    a single transient OSS failure must not disable backups until node restart)."""
    monkeypatch.setattr(scheduler_mod, "_OSS_RETRY_COOLDOWN_SECONDS", 0.0)
    fake = FakeSnapshotOSS()
    calls: list[int] = []

    def _flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("transient blip")
        return fake

    service = WorkspaceBackupService(apps_root=str(tmp_path), self_config=_self_config(), oss_factory=_flaky)
    root = tmp_path / "preview" / "app-1"
    write_app_tree(root, {"workspace/a.txt": b"hello"})

    async def run():
        with pytest.raises(BackupIOError):
            await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        result = await service.snapshot(app_id="app-1", role="preview", app_root=str(root))
        assert result.snapshot_key in fake.store

    asyncio.run(run())
    assert len(calls) == 2

"""WorkspaceBackupService — shared backup plumbing + the periodic scheduler.

One service instance per node process owns:

- the per-(app, role) **in-flight registry** shared by the manual HTTP routes
  (``POST .../workspace-backup/snapshot`` / ``/restore``) and the periodic
  scheduler, so a scheduled sweep can never overlap a manual snapshot or a
  restore on the same app;
- the manual snapshot/restore entry points (pack + retention, restore) run on
  worker threads (``asyncio.to_thread``) so a large workspace never blocks the
  node's event loop;
- the asyncio scheduler: one sweep at startup, then one every
  ``AGENT_NODE_WORKSPACE_BACKUP_INTERVAL_SECONDS``. Disabled switch, missing
  OSS credentials, or an unbound node (no ``logical_node_id``) all downgrade
  to warning logs — snapshots only ever exist under a logical node identity
  (``agent-workspace-backup/{logical_node_id}/...``).

Config is env-only (contract §4): ``AGENT_NODE_WORKSPACE_BACKUP_ENABLED``
(default false), ``_INTERVAL_SECONDS`` (86400 / 1天, 2026-11-18),
``_RETAIN_COUNT`` (3, 2026-11-18), ``_RETENTION_DAYS`` (7).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.workspace_backup import restore as restore_mod
from core.agent_sdk.node.workspace_backup import snapshot as snapshot_mod
from core.agent_sdk.node.workspace_backup.oss import SnapshotOSS, build_snapshot_oss, oss_credentials_present
from core.agent_sdk.node.workspace_backup.progress import ProgressReporter
from core.agent_sdk.node.workspace_backup.restore import RestoreIOError
from core.agent_sdk.node.workspace_backup.snapshot import BackupIOError, SnapshotResult

if TYPE_CHECKING:
    from core.agent_sdk.node.self_config import NodeSelfConfig

logger = logging.getLogger(__name__)

_ENV_ENABLED = "AGENT_NODE_WORKSPACE_BACKUP_ENABLED"
_ENV_INTERVAL_SECONDS = "AGENT_NODE_WORKSPACE_BACKUP_INTERVAL_SECONDS"
_ENV_RETAIN_COUNT = "AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT"
_ENV_RETENTION_DAYS = "AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS"
_ENV_MAX_BYTES = "AGENT_NODE_WORKSPACE_BACKUP_MAX_BYTES"
# Q5 容量闸默认: 超出该值的工作区直接拒绝备份(10 GiB;0 = 不限制)
_DEFAULT_MAX_BYTES = 10 * 1024**3

_ROLES = (RuntimeRole.PREVIEW.value, RuntimeRole.PUBLISHED.value)

# CR F2: cooldown before retrying OSS storage construction after a failure — one
# transient construction failure fast-fails for this window (no head_bucket hot-loop)
# and then self-heals, instead of permanently disabling backups until node restart.
_OSS_RETRY_COOLDOWN_SECONDS = 60.0


class BackupNotAvailableError(Exception):
    """Backup disabled, OSS credentials missing, or node unbound; surfaces as 503."""


class BackupInProgressError(Exception):
    """A snapshot/restore is already in flight for this (app, role); 409."""


class RestoreInProgressError(Exception):
    """A snapshot/restore is already in flight for this (app, role); 409."""


@dataclass(frozen=True)
class BackupConfig:
    enabled: bool = False
    interval_seconds: int = 86400  # 2026-11-18: 产品缺省一天一次(用户拍板)
    retain_count: int = 3  # 2026-11-18: 每 (app, role) 缺省 3 份(用户拍板)
    retention_days: int = 7
    max_bytes: int = _DEFAULT_MAX_BYTES

    @staticmethod
    def _bool(raw: str | None, default: bool) -> bool:
        if raw is None:
            return default
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    @staticmethod
    def _int(raw: str | None, default: int, minimum: int) -> int:
        if raw is None:
            return default
        try:
            value = int(raw.strip())
        except ValueError:
            logger.warning("invalid integer env value %r; using default %d", raw, default)
            return default
        return value if value >= minimum else default

    @classmethod
    def from_env(cls) -> BackupConfig:
        return cls(
            enabled=cls._bool(os.environ.get(_ENV_ENABLED), False),
            interval_seconds=cls._int(os.environ.get(_ENV_INTERVAL_SECONDS), 86400, minimum=1),
            retain_count=cls._int(os.environ.get(_ENV_RETAIN_COUNT), 3, minimum=1),
            retention_days=cls._int(os.environ.get(_ENV_RETENTION_DAYS), 7, minimum=1),
            max_bytes=cls._int(os.environ.get(_ENV_MAX_BYTES), _DEFAULT_MAX_BYTES, minimum=0),
        )


class WorkspaceBackupService:
    def __init__(
        self,
        *,
        apps_root: str,
        self_config: NodeSelfConfig,
        oss_factory: Callable[[], SnapshotOSS | None] = build_snapshot_oss,
        progress_factory: Callable[[str, str, str], ProgressReporter | None] | None = None,
        live_targets_fetcher: Callable[[], set[tuple[str, str]] | None] | None = None,
    ) -> None:
        self._apps_root = Path(apps_root)
        self._self_config = self_config
        self._oss_factory = oss_factory
        self._progress_factory = progress_factory
        # 存活(可用于备份的)清单提供者: 返回 {(app_id, role)}; None = 未配置(退化为
        # 扫全部磁盘, 兼容未接线场景)。返回 None 时 sweep 跳过(closed 失败姿态)。
        # 注入的 fetcher 每次 sweep 调一次, 让 sweep 只备份控制面认定的存活 app。
        self._live_targets_fetcher = live_targets_fetcher
        self._oss: SnapshotOSS | None = None
        # CR F2: failure timestamp instead of a permanent latch — fast-fail for a short
        # cooldown after a construction failure (avoids a head_bucket hot-loop), then
        # retry so one transient OSS blip no longer kills backups until node restart.
        self._oss_failed_at: float | None = None
        self._in_flight: set[tuple[str, str]] = set()
        self._scheduler_task: asyncio.Task | None = None

    def _progress(self, node_id: str, app_id: str, role: str) -> ProgressReporter | None:
        if self._progress_factory is None:
            return None
        return self._progress_factory(node_id, app_id, role)

    def _fetch_live_targets(self) -> set[tuple[str, str]] | None:
        """Fetch the live (app_id, role) set from the control plane (fix #2).

        Returns ``None`` when the fetcher is unwired or the console is unreachable —
        the caller then skips the sweep instead of re-snapshotting orphaned dirs. When a
        fetcher is wired, an empty set means "no live apps on this node" (sweep is a
        no-op), which is distinct from ``None`` (can't verify → skip).
        """
        if self._live_targets_fetcher is None:
            return None
        try:
            return self._live_targets_fetcher()
        except Exception:
            logger.warning("live targets fetch failed; sweep will skip this round", exc_info=True)
            return None

    # --- availability -------------------------------------------------------

    def is_available(self) -> bool:
        """Enabled switch + OSS credentials + bound logical node identity."""
        return bool(BackupConfig.from_env().enabled and self._self_config.logical_node_id and oss_credentials_present())

    async def _require_available(self) -> tuple[str, SnapshotOSS]:
        node_id = self._self_config.logical_node_id
        if not node_id:
            raise BackupNotAvailableError("node is not bound to a logical node id")
        if not oss_credentials_present():
            raise BackupNotAvailableError("JDCLOUD_OSS_* credentials are missing")
        if not BackupConfig.from_env().enabled:
            raise BackupNotAvailableError("AGENT_NODE_WORKSPACE_BACKUP_ENABLED is false")
        if self._oss is None:
            cooled_down = (
                self._oss_failed_at is None or (time.monotonic() - self._oss_failed_at) >= _OSS_RETRY_COOLDOWN_SECONDS
            )
            if not cooled_down:
                raise BackupIOError("OSS storage construction recently failed; retry after cooldown")
            try:
                # JDCloudOSSStorage construction pings the bucket (head_bucket) — a blocking
                # network call that must never run on the node's event loop.
                self._oss = await asyncio.to_thread(self._oss_factory)
                self._oss_failed_at = None
            except Exception as error:
                self._oss_failed_at = time.monotonic()
                raise BackupIOError("failed to construct OSS storage") from error
        if self._oss is None:
            raise BackupNotAvailableError("OSS storage is unavailable")
        return node_id, self._oss

    # --- in-flight registry (single event loop, acquire before first await) -

    def _try_acquire(self, app_id: str, role: str) -> bool:
        token = (app_id, role)
        if token in self._in_flight:
            return False
        self._in_flight.add(token)
        return True

    def _release(self, app_id: str, role: str) -> None:
        self._in_flight.discard((app_id, role))

    # --- manual entry points (HTTP routes) ----------------------------------

    async def snapshot(self, *, app_id: str, role: str, app_root: str) -> SnapshotResult:
        node_id, oss = await self._require_available()
        if not self._try_acquire(app_id, role):
            raise BackupInProgressError(f"snapshot already in flight for {app_id}/{role}")
        recorder = self._progress(node_id, app_id, role)
        try:
            result = await asyncio.to_thread(
                snapshot_mod.pack_snapshot,
                app_root=app_root,
                app_id=app_id,
                role=role,
                node_id=node_id,
                oss=oss,
                max_bytes=BackupConfig.from_env().max_bytes,
                progress=recorder,
            )
            config = BackupConfig.from_env()
            try:
                deleted = await asyncio.to_thread(
                    snapshot_mod.retention_cleanup,
                    node_id=node_id,
                    app_id=app_id,
                    role=role,
                    oss=oss,
                    retain_count=config.retain_count,
                    retention_days=config.retention_days,
                )
                if deleted:
                    logger.info(
                        "workspace backup retention removed %d snapshot(s) for %s/%s", len(deleted), app_id, role
                    )
            except Exception:
                # Retention must never fail a completed snapshot (contract §4:
                # "失败记日志不阻塞").
                logger.warning("retention cleanup failed for %s/%s", app_id, role, exc_info=True)
            return result
        finally:
            if recorder is not None:
                recorder.clear()
            self._release(app_id, role)

    async def restore(self, *, app_id: str, role: str, app_root: str, snapshot_key: str) -> None:
        node_id, oss = await self._require_available()
        restore_mod.validate_snapshot_key(node_id=node_id, app_id=app_id, role=role, snapshot_key=snapshot_key)
        if not self._try_acquire(app_id, role):
            raise RestoreInProgressError(f"restore already in flight for {app_id}/{role}")
        recorder = self._progress(node_id, app_id, role)
        try:
            await asyncio.to_thread(
                restore_mod.restore_snapshot,
                snapshot_key=snapshot_key,
                node_id=node_id,
                app_id=app_id,
                role=role,
                app_root=app_root,
                oss=oss,
                progress=recorder,
            )
        finally:
            if recorder is not None:
                recorder.clear()
            self._release(app_id, role)

    # --- periodic scheduler ---------------------------------------------------

    async def start_scheduler(self) -> None:
        config = BackupConfig.from_env()
        if not config.enabled:
            logger.info("workspace backup scheduler disabled (%s=false)", _ENV_ENABLED)
            return
        if self._scheduler_task is not None:
            return
        self._scheduler_task = asyncio.create_task(self._loop(), name="agent-node-workspace-backup")

    async def stop_scheduler(self) -> None:
        task, self._scheduler_task = self._scheduler_task, None
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.run_all_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("workspace backup sweep failed")
            interval = BackupConfig.from_env().interval_seconds
            await asyncio.sleep(interval)

    async def run_all_once(self) -> None:
        """One sweep over ``{apps_root}/{role}/{app_id}``; every failure is per-app."""

        config = BackupConfig.from_env()
        if not config.enabled:
            logger.info("workspace backup sweep skipped: %s=false", _ENV_ENABLED)
            return
        if not self._self_config.logical_node_id:
            logger.warning("workspace backup sweep skipped: node not bound (no logical node id)")
            return
        if not oss_credentials_present():
            logger.warning("workspace backup sweep skipped: JDCLOUD_OSS_* credentials missing")
            return
        # 只备份存活应用(fix #2): 向控面拉存活清单; 拉不到(closed 姿态)跳过本轮,
        # 绝不再把孤儿目录当存活应用快照。
        live = await asyncio.to_thread(self._fetch_live_targets)
        if live is None:
            logger.warning("workspace backup sweep skipped: live targets unavailable")
            return
        for role in _ROLES:
            role_dir = self._apps_root / role
            if not role_dir.is_dir():
                continue
            for child in sorted(role_dir.iterdir()):
                if not child.is_dir() or child.name.startswith("."):
                    continue
                if (child.name, role) not in live:
                    logger.info("workspace backup sweep skips non-live dir %s/%s", role, child.name)
                    continue
                try:
                    result = await self.snapshot(app_id=child.name, role=role, app_root=str(child))
                    logger.info("workspace snapshot uploaded: %s (%d bytes)", result.snapshot_key, result.size_bytes)
                except BackupInProgressError:
                    logger.warning("workspace snapshot already in flight for %s/%s; sweep skips it", child.name, role)
                except (BackupIOError, RestoreIOError, BackupNotAvailableError) as error:
                    logger.warning("workspace snapshot failed for %s/%s: %s", child.name, role, error)
                except Exception:
                    logger.exception("workspace snapshot failed for %s/%s", child.name, role)

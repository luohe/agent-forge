"""Agent Workspace 灾难备份 — Console 控制面服务层 (agent-workspace-backup B2).

契约: docs/action/需求开发/05-接口与数据契约/agent-workspace-backup-api.md §3.

三个能力:

- ``list_snapshots``: Console 经统一存储入口(STORAGE_TYPE 工厂,当前仅 JD Cloud OSS
  后端满足快照契约)直连 OSS 列 ``{logical}/{app}/{role}/`` 前缀(不经 Node Agent);
  后端不是 jdcloud-oss 或缺凭证 → ``enabled=false`` + 空列表,不报错。
- ``restore_snapshot``: key 前缀校验 → app 绑定 → 实例 stopped (DB 快速拒绝) →
  经 ``NodeAgentClient``(internal_url)转发节点恢复,节点错误码原样映射。
- ``backup_node``: 列名下应用(``agent_app_node_bindings`` + ``apps``,复用
  ``list_node_apps``),对每个 (app, role) fan-out 调节点快照,逐 app 汇总、
  单个失败不阻断其余(部分成功语义,无事务要求)。

模块级工厂 ``build_node_client`` / ``build_oss_storage`` / ``jdcloud_oss_configured``
故意留在模块命名空间里,集成测试 monkeypatch 它们即可截断 OSS 与节点 HTTP 出口。
"""

from __future__ import annotations

import json
import logging
import posixpath
from datetime import UTC, datetime
from operator import itemgetter
from typing import Any, cast

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from configs import dify_config
from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from extensions.ext_redis import redis_client
from extensions.ext_storage import Storage
from extensions.storage.jdcloud_oss_storage import JDCloudOSSStorage
from extensions.storage.storage_type import StorageType
from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import (
    AgentAppInstance,
    AgentAppNodeBinding,
    AgentWorkspaceBackupSnapshot,
    AppInstanceStatus,
    Node,
)
from services.agent_node_management_service import NodeNotBoundError, NodeNotFoundError, list_node_apps

logger = logging.getLogger(__name__)

SNAPSHOT_KEY_ROOT = "agent-workspace-backup"
_SNAPSHOT_SUFFIX = ".tar.zst"
_DEFAULT_RETAIN_COUNT = 3  # 契约 §4 缺省值(2026-11-18 改 3 份/天一次);env 键定义在节点侧,控制面只读存在值

# A 方案进度载体(Redis): 节点写 per-(app,role) 字节进度, Console 写扇出 run 计数。
_RUN_PROGRESS_KEY = "agent:node:backup:run:{}"
_RUN_PROGRESS_TTL_SECONDS = 300
_PROGRESS_KEY_PREFIX = "agent:node:backup:progress:{}:"

# 恢复前置闸: 只在「真有容器在跑」时拒——RUNNING 是跑着;INITIALIZING 在建目录/自检。
# STOPPED/READY/UNAVAILABLE/MAINTENANCE 都无活跃容器, 换机重绑后实例是 UNAVAILABLE(无容器),
# 必须放行恢复(节点侧仍会做容器权威校验)。
_RESTORE_BLOCK_STATUSES = frozenset({AppInstanceStatus.RUNNING, AppInstanceStatus.INITIALIZING})


# ─────────────── service-layer errors (controller maps to agent 域 HTTP 错误) ───────────────


class WorkspaceBackupError(Exception):
    """Base class for workspace-backup failures. Carries the stable wire code."""

    error_code = "node_backup_failed"


class BackupNotEnabledError(WorkspaceBackupError):
    error_code = "backup_not_enabled"


class BackupInProgressError(WorkspaceBackupError):
    error_code = "backup_in_progress"


class BackupTooLargeError(WorkspaceBackupError):
    error_code = "backup_too_large"


class RestoreInProgressError(WorkspaceBackupError):
    error_code = "restore_in_progress"


class ContainerRunningError(WorkspaceBackupError):
    error_code = "container_running"


class InvalidSnapshotKeyError(WorkspaceBackupError):
    error_code = "invalid_snapshot_key"


class SnapshotNotFoundError(WorkspaceBackupError):
    error_code = "snapshot_not_found"


class InvalidAppBindingError(WorkspaceBackupError):
    error_code = "invalid_app_binding"


class NodeBackupFailedError(WorkspaceBackupError):
    error_code = "node_backup_failed"


_NODE_ERROR_CLASSES: dict[str, type[WorkspaceBackupError]] = {
    BackupNotEnabledError.error_code: BackupNotEnabledError,
    BackupInProgressError.error_code: BackupInProgressError,
    BackupTooLargeError.error_code: BackupTooLargeError,
    RestoreInProgressError.error_code: RestoreInProgressError,
    ContainerRunningError.error_code: ContainerRunningError,
    InvalidSnapshotKeyError.error_code: InvalidSnapshotKeyError,
    SnapshotNotFoundError.error_code: SnapshotNotFoundError,
}


def node_error_to_service_error(error: Exception) -> WorkspaceBackupError:
    """Translate a node-side failure into a service error, preserving the node's code.

    The node's error body is ``{"code": "..."}``; ``NodeHttpTransport`` surfaces it as a
    raw ``httpx.HTTPStatusError`` (workspace-backup paths are not lifecycle endpoints, so
    no transport-level translation kicks in first). Unknown statuses, unknown codes and
    transport faults (node unreachable) collapse into ``node_backup_failed``.
    """
    if isinstance(error, httpx.HTTPStatusError):
        code: object = None
        try:
            payload = error.response.json()
        except (ValueError, TypeError):
            payload = None
        if isinstance(payload, dict):
            code = payload.get("code")
        error_class = _NODE_ERROR_CLASSES.get(code) if isinstance(code, str) else None
        if error_class is not None:
            return error_class(f"node rejected with {code}")
        return NodeBackupFailedError(f"node returned HTTP {error.response.status_code} (code={code!r})")
    if isinstance(error, httpx.HTTPError):
        return NodeBackupFailedError(f"node unreachable: {error}")
    return NodeBackupFailedError(str(error))


# ─────────────── node client (contract §2 surface, control side) ───────────────


class WorkspaceBackupNodeClient(NodeAgentClient):
    """``NodeAgentClient`` extended with the workspace-backup control endpoints."""

    def snapshot_workspace_backup(self, key: RuntimeInstanceKey) -> dict[str, Any]:
        return self._transport.post(self._url(key, "/workspace-backup/snapshot"), {})

    def restore_workspace_backup(self, key: RuntimeInstanceKey, *, snapshot_key: str) -> dict[str, Any]:
        return self._transport.post(self._url(key, "/workspace-backup/restore"), {"snapshot_key": snapshot_key})


# ─────────────── module-level factories (integration tests patch these seams) ───────────────


def jdcloud_oss_configured() -> bool:
    """统一存储入口选中 JD Cloud OSS 且凭证齐备(否则 → 列表 enabled=false,不报错)。"""
    return dify_config.STORAGE_TYPE == StorageType.JDCLOUD_OSS and bool(
        dify_config.JDCLOUD_OSS_ACCESS_KEY
        and dify_config.JDCLOUD_OSS_SECRET_KEY
        and dify_config.JDCLOUD_OSS_BUCKET_NAME
    )


def build_oss_storage() -> JDCloudOSSStorage:
    """Console 直连 OSS 的存储句柄 —— 与统一上传入口同一工厂构造(同一 boto3 client/folder 约定)。"""
    return cast(JDCloudOSSStorage, Storage.get_storage_factory(dify_config.STORAGE_TYPE)())


def build_node_client(internal_url: str) -> WorkspaceBackupNodeClient:
    return WorkspaceBackupNodeClient(transport=NodeHttpTransport(), node_url=internal_url)


# ─────────────── pure helpers ───────────────


def expected_snapshot_prefix(*, node_id: str, app_id: str, role: str | RuntimeRole) -> str:
    return f"{SNAPSHOT_KEY_ROOT}/{node_id}/{app_id}/{role}/"


def validate_snapshot_key(*, node_id: str, app_id: str, role: str | RuntimeRole, snapshot_key: Any) -> str:
    """跨节点/跨 app/跨 role 的 key 一律拒绝;后缀必须 ``.tar.zst``。"""
    prefix = expected_snapshot_prefix(node_id=node_id, app_id=app_id, role=role)
    if (
        not isinstance(snapshot_key, str)
        or not snapshot_key.startswith(prefix)
        or not snapshot_key.endswith(_SNAPSHOT_SUFFIX)
        # 前缀之后必须还有文件名段;"前缀即全文"或尾部目录都不是合法快照 key
        or "/" in snapshot_key[len(prefix) :]
        or len(snapshot_key) <= len(prefix) + len(_SNAPSHOT_SUFFIX)
    ):
        raise InvalidSnapshotKeyError(f"snapshot_key must live under {prefix} and end with {_SNAPSHOT_SUFFIX}")
    return snapshot_key


def _parse_snapshot_time(logical_key: str) -> datetime | None:
    """从 key 时间戳段(yyyyMMdd-HHmmss,UTC)解析快照时间;不合规的对象跳过。"""
    name = logical_key.rsplit("/", 1)[-1]
    if not name.endswith(_SNAPSHOT_SUFFIX):
        return None
    stamp = name[: -len(_SNAPSHOT_SUFFIX)]
    try:
        return datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def _parse_node_time(value: object) -> datetime | None:
    """Parse the node's ISO-8601 snapshot time (``YYYY-MM-DDTHH:MM:SSZ``) to naive UTC."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).astimezone(UTC).replace(tzinfo=None)
    except ValueError:
        return None


def _require_node(session: Session, node_id: str) -> Node:
    node = session.get(Node, node_id)
    if node is None:
        raise NodeNotFoundError(node_id)
    return node


def _require_bound_node(session: Session, node_id: str) -> Node:
    node = _require_node(session, node_id)
    if node.physical_node_id is None or not node.internal_url:
        raise NodeNotBoundError(node_id)
    return node


def _require_app_binding(session: Session, *, node_id: str, app_id: str) -> None:
    binding = session.get(AgentAppNodeBinding, app_id)
    if binding is None or binding.node_id != node_id:
        raise InvalidAppBindingError(f"app {app_id} is not bound to node {node_id}")


# ─────────────── §3.1 快照列表(账本为权威,OSS 合并兜底) ───────────────


def _list_oss_snapshots(storage: JDCloudOSSStorage, *, node_id: str, app_id: str, role: str) -> list[dict[str, Any]]:
    """List OSS objects under one (node, app, role) prefix as logical-key dicts (unsorted)."""
    logical_prefix = expected_snapshot_prefix(node_id=node_id, app_id=app_id, role=role)
    physical_prefix = posixpath.join(storage.folder, logical_prefix) if storage.folder else logical_prefix
    folder_prefix = f"{storage.folder}/" if storage.folder else ""

    snapshots: list[dict[str, Any]] = []
    request: dict[str, Any] = {
        "Bucket": storage.bucket_name,
        "Prefix": physical_prefix,
        "MaxKeys": 1000,
    }
    while True:
        page = storage.client.list_objects_v2(**request)
        for item in page.get("Contents", []):
            physical_key = item.get("Key")
            if not isinstance(physical_key, str) or not physical_key.startswith(folder_prefix):
                continue
            logical_key = physical_key[len(folder_prefix) :] if folder_prefix else physical_key
            if not logical_key.startswith(logical_prefix):
                continue
            taken_at = _parse_snapshot_time(logical_key)
            if taken_at is None:
                continue
            snapshots.append(
                {
                    "snapshot_key": logical_key,
                    "time": taken_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "size_bytes": int(item.get("Size") or 0),
                }
            )
        if not page.get("IsTruncated"):
            break
        token = page.get("NextContinuationToken")
        if not token:
            break
        request["ContinuationToken"] = token
    return snapshots


def list_snapshots(session: Session, *, node_id: str, app_id: str, role: str) -> dict[str, Any]:
    """List the (node, app, role) snapshots, newest first, capped at the retain count.

    Ledger-first (决策 D4): authoritative rows from ``agent_workspace_backup_snapshots``;
    OSS prefix is only merged in for **unledgered** objects (node periodic-sweep
    snapshots), deduped by ``snapshot_key``. No longer requires the app to be currently
    bound — unbind/delete keeps historical snapshots listable. ``enabled`` reflects
    whether the snapshot contract (jdcloud-oss) is configured; ledger rows are returned
    regardless so history stays visible even without OSS credentials.
    """
    _require_node(session, node_id)
    ledger_rows = session.scalars(
        select(AgentWorkspaceBackupSnapshot)
        .where(
            AgentWorkspaceBackupSnapshot.node_id == node_id,
            AgentWorkspaceBackupSnapshot.app_id == app_id,
            AgentWorkspaceBackupSnapshot.runtime_role == role,
        )
        .order_by(AgentWorkspaceBackupSnapshot.taken_at.desc())
    ).all()

    snapshots: list[dict[str, Any]] = [
        {
            "snapshot_key": row.snapshot_key,
            "time": row.taken_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "size_bytes": row.size_bytes,
        }
        for row in ledger_rows
    ]

    oss_configured = jdcloud_oss_configured()
    if oss_configured:
        try:
            oss_entries = _list_oss_snapshots(build_oss_storage(), node_id=node_id, app_id=app_id, role=role)
        except Exception:
            # OSS 瞬断时绝不"对账"删账本行——列举失败不代表对象不存在;
            # 直接按账本原样返回,避免把尚存快照误标为已清理。
            logger.warning("node %s snapshot list: OSS listing failed; serving ledger as-is", node_id, exc_info=True)
            oss_entries = None
        if oss_entries is not None:
            # 自愈合(CR #5): OSS 列举是完整权威视图(全量跟分页),账本行对象已不存在的
            # (节点周期清扫只删 OSS 不删账本)从响应过滤,并顺手从账本删除,
            # 防止列表长期提供恢复即 404 的陈旧行(也是表的坏帐回收口)。
            oss_keys = {entry["snapshot_key"] for entry in oss_entries}
            stale_keys = {row.snapshot_key for row in ledger_rows if row.snapshot_key not in oss_keys}
            if stale_keys:
                deleted = 0
                for row in ledger_rows:
                    if row.snapshot_key in stale_keys:
                        session.delete(row)
                        deleted += 1
                ledger_rows = [row for row in ledger_rows if row.snapshot_key not in stale_keys]
                snapshots = [entry for entry in snapshots if entry["snapshot_key"] not in stale_keys]
                # 服务自带头写(自愈合 GC,非请求语义);失败只记录,不阻碍列表。
                try:
                    session.commit()
                    logger.info("node %s snapshot list: pruned %d stale ledger row(s)", node_id, deleted)
                except Exception:
                    session.rollback()
                    logger.warning("node %s snapshot list: stale ledger prune failed", node_id, exc_info=True)
            ledger_keys = {entry["snapshot_key"] for entry in snapshots}
            for entry in oss_entries:
                if entry["snapshot_key"] not in ledger_keys:
                    snapshots.append(entry)

    snapshots.sort(key=itemgetter("time"), reverse=True)
    retain_count = int(getattr(dify_config, "AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT", _DEFAULT_RETAIN_COUNT) or 0)
    if retain_count > 0:
        snapshots = snapshots[:retain_count]
    return {"enabled": oss_configured, "snapshots": snapshots}


# ─────────────── §3.2 手动恢复(Console → Node 内网通道) ───────────────


def restore_snapshot(
    session: Session,
    *,
    node_id: str,
    app_id: str,
    role: RuntimeRole,
    snapshot_key: Any,
) -> dict[str, Any]:
    """校验链: node → key 前缀 → app 绑定 → 实例 stopped (DB) → 转发节点恢复(原样透传)."""
    node = _require_bound_node(session, node_id)
    validate_snapshot_key(node_id=node_id, app_id=app_id, role=role, snapshot_key=snapshot_key)
    _require_app_binding(session, node_id=node_id, app_id=app_id)
    # Console 侧 DB 快速拒绝:节点侧再权威校验一次(契约 §3.2)。
    # 无实例行(从未 provision 成功)按"无在跑容器"放行,交给节点裁决。
    instance = session.scalar(
        select(AgentAppInstance).where(
            AgentAppInstance.app_id == app_id,
            AgentAppInstance.runtime_role == role,
        )
    )
    if instance is not None and instance.status in _RESTORE_BLOCK_STATUSES:
        raise ContainerRunningError(f"instance for app {app_id}/{role} is {instance.status}; stop it first")

    client = build_node_client(node.internal_url or "")
    try:
        result = client.restore_workspace_backup(
            RuntimeInstanceKey(app_id=app_id, role=role),
            snapshot_key=snapshot_key,
        )
    except Exception as error:
        raise node_error_to_service_error(error) from error
    return {"restored": bool(result.get("restored", True))}


# ─────────────── §3.3 节点级一键备份(编排 fan-out) ───────────────


# ─────────────── A 方案进度(Redis, best-effort) ───────────────


def _report_run_progress(node_id: str, *, done: int, total: int, phase: str) -> None:
    try:
        redis_client.set(
            _RUN_PROGRESS_KEY.format(node_id),
            json.dumps({"done_count": done, "total_count": total, "phase": phase}),
            ex=_RUN_PROGRESS_TTL_SECONDS,
        )
    except Exception:
        return


def _clear_run_progress(node_id: str) -> None:
    try:
        redis_client.delete(_RUN_PROGRESS_KEY.format(node_id))
    except Exception:
        return


def backup_progress(session: Session, *, node_id: str) -> dict[str, Any]:
    """Node-level backup/restore progress snapshot (run counter + per-(app,role) bytes).

    Reads the Redis keys the node and the Console fan-out write; missing/unreadable
    Redis degrades to ``{run: null, items: []}`` — progress is never an error.
    """
    _require_node(session, node_id)
    run: dict[str, Any] | None = None
    items: list[dict[str, Any]] = []
    try:
        raw_run = redis_client.get(_RUN_PROGRESS_KEY.format(node_id))
        if raw_run:
            run = json.loads(raw_run)
        prefix = _PROGRESS_KEY_PREFIX.format(node_id)
        for key in redis_client.scan_iter(f"{prefix}*"):
            suffix = key[len(prefix) :] if key.startswith(prefix) else ""
            app_id, _, role = suffix.partition(":")
            raw_item = redis_client.get(key)
            if not app_id or not role or not raw_item:
                continue
            data = json.loads(raw_item)
            items.append(
                {
                    "app_id": app_id,
                    "role": role,
                    "phase": data.get("phase"),
                    "done_bytes": data.get("done_bytes", 0),
                    "total_bytes": data.get("total_bytes", 0),
                }
            )
    except Exception:
        logger.warning("node %s backup progress read failed; serving empty", node_id, exc_info=True)
    return {"run": run, "items": items}


def backup_node(session: Session, *, node_id: str) -> dict[str, Any]:
    """Snapshot every (app, role) under the node; per-item failures never abort the rest."""
    node = _require_bound_node(session, node_id)
    apps = list_node_apps(session, node_id=node_id)
    if not apps:
        return {"results": []}

    # Fan out only to roles that actually have a provisioned instance on this node.
    # The node-side packer raises backup_io_error when an app root has neither
    # claude/ nor workspace/, and the periodic sweep only visits real data dirs — so
    # an app bound but never provisioned in a role has nothing to snapshot and is
    # skipped here rather than surfaced as a spurious per-role failure (B1 alignment).
    provisioned_roles: set[tuple[str, RuntimeRole]] = {
        (instance.app_id, instance.runtime_role)
        for instance in session.scalars(select(AgentAppInstance).where(AgentAppInstance.node_id == node_id))
    }

    client = build_node_client(node.internal_url or "")
    results: list[dict[str, Any]] = []
    ledger_rows: list[AgentWorkspaceBackupSnapshot] = []
    planned = sum(
        1
        for app in apps
        for role in (RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED)
        if isinstance(app.get("app_id"), str) and app["app_id"] and (app["app_id"], role) in provisioned_roles
    )
    _report_run_progress(node_id, done=0, total=planned, phase="backup")
    done = 0
    for app in apps:
        app_id = app["app_id"]
        if not isinstance(app_id, str) or not app_id:
            continue  # defensive; list_node_apps always carries the binding's app_id
        for role in (RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED):
            if (app_id, role) not in provisioned_roles:
                continue
            entry: dict[str, Any] = {"app_id": app_id, "runtime_role": role.value}
            try:
                payload = client.snapshot_workspace_backup(RuntimeInstanceKey(app_id=app_id, role=role))
                if not payload.get("empty"):
                    entry.update(
                        {
                            "snapshot_key": payload.get("snapshot_key"),
                            "size_bytes": payload.get("size_bytes"),
                            "time": payload.get("time"),
                        }
                    )
                    # 决策 D4: Console 触发备份成功即落一行账本(上传仍走统一入口,账本只记元数据)。
                    # 先入暂存列表,fan-out 结束后统一去重落库(key 秒级,同秒重备份会撞唯一索引)。
                    snapshot_key = payload.get("snapshot_key")
                    if isinstance(snapshot_key, str) and snapshot_key:
                        ledger_rows.append(
                            AgentWorkspaceBackupSnapshot(
                                node_id=node.node_id,
                                app_id=app_id,
                                runtime_role=role,
                                snapshot_key=snapshot_key,
                                size_bytes=int(payload.get("size_bytes") or 0),
                                taken_at=_parse_node_time(payload.get("time")) or naive_utc_now(),
                            )
                        )
                    results.append(entry)
                # payload.empty=True: 无可备份内容 — 不算失败、不进 results、不入账本。
            except Exception as error:
                mapped = node_error_to_service_error(error)
                logger.info(
                    "node %s backup fan-out: %s/%s failed with %s (%s)",
                    node.node_id,
                    app_id,
                    role.value,
                    mapped.error_code,
                    mapped,
                )
                entry.update({"error_code": mapped.error_code, "error_message": str(mapped)})
                results.append(entry)
            done += 1
            _report_run_progress(node_id, done=done, total=planned, phase="backup")
    _clear_run_progress(node_id)

    # CR #6: 账本行幂等落库——同一 key 已存在则跳过(例如同秒内手动备份后又触发一键备份、
    # 或同一 fan-out 内节点返回了重复 key),避免唯一索引撞车把整个 fan-out 提交打挂。
    if ledger_rows:
        incoming_keys = {row.snapshot_key for row in ledger_rows}
        existing_keys = set(
            session.scalars(
                select(AgentWorkspaceBackupSnapshot.snapshot_key).where(
                    AgentWorkspaceBackupSnapshot.snapshot_key.in_(incoming_keys)
                )
            )
        )
        for row in ledger_rows:
            if row.snapshot_key not in existing_keys:
                session.add(row)
    return {"results": results}


# ─────────────── §3.4 节点最近备份摘要(换机指引清单「备份」步状态) ───────────────


def _list_oss_node_entries(storage: JDCloudOSSStorage, *, node_id: str) -> list[tuple[str, datetime]]:
    """One-shot OSS listing of the whole ``{node_id}`` prefix as (logical_key, taken_at) pairs.

    Used by the node-level latest summary so periodic-sweep snapshots (not ledgered)
    also surface as the node's most recent backup.
    """
    logical_prefix = f"{SNAPSHOT_KEY_ROOT}/{node_id}/"
    physical_prefix = posixpath.join(storage.folder, logical_prefix) if storage.folder else logical_prefix
    folder_prefix = f"{storage.folder}/" if storage.folder else ""

    entries: list[tuple[str, datetime]] = []
    request: dict[str, Any] = {"Bucket": storage.bucket_name, "Prefix": physical_prefix, "MaxKeys": 1000}
    while True:
        page = storage.client.list_objects_v2(**request)
        for item in page.get("Contents", []):
            physical_key = item.get("Key")
            if not isinstance(physical_key, str) or not physical_key.startswith(folder_prefix):
                continue
            logical_key = physical_key[len(folder_prefix) :] if folder_prefix else physical_key
            taken_at = _parse_snapshot_time(logical_key)
            if taken_at is None:
                continue
            entries.append((logical_key, taken_at.replace(tzinfo=None)))
        if not page.get("IsTruncated"):
            break
        token = page.get("NextContinuationToken")
        if not token:
            break
        request["ContinuationToken"] = token
    return entries


def latest_backup_summary(session: Session, *, node_id: str) -> dict[str, Any]:
    """Latest snapshot time + total count across BOTH sources (ledger ∪ OSS).

    Ledger rows are Console-triggered backups (决策 D4); OSS carries the node periodic
    sweep, whose timestamps also count as "最近备份" for the migration checklist's
    backup step. ``count`` is the deduped union of known snapshot keys. OSS listing
    is best-effort — a transient failure degrades to ledger-only rather than hiding
    existing history. ``enabled`` keeps the same jdcloud-oss-configured口径 as §3.1.
    """
    _require_node(session, node_id)
    latest_time: datetime | None = None
    seen_keys: set[str] = set()
    for key, taken in session.execute(
        select(AgentWorkspaceBackupSnapshot.snapshot_key, AgentWorkspaceBackupSnapshot.taken_at).where(
            AgentWorkspaceBackupSnapshot.node_id == node_id
        )
    ).all():
        seen_keys.add(key)
        if latest_time is None or taken > latest_time:
            latest_time = taken

    oss_configured = jdcloud_oss_configured()
    if oss_configured:
        try:
            for key, taken in _list_oss_node_entries(build_oss_storage(), node_id=node_id):
                seen_keys.add(key)
                if latest_time is None or taken > latest_time:
                    latest_time = taken
        except Exception:
            # OSS 瞬断不误伤: 只用账本的口径返回(D4 自愈合同款安全闸)。
            logger.warning(
                "node %s latest backup summary: OSS listing failed; serving ledger only",
                node_id,
                exc_info=True,
            )

    return {
        "enabled": oss_configured,
        "latest": None
        if latest_time is None
        else {"time": latest_time.strftime("%Y-%m-%dT%H:%M:%SZ"), "count": len(seen_keys)},
    }

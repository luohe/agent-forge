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
from extensions.ext_storage import Storage
from extensions.storage.jdcloud_oss_storage import JDCloudOSSStorage
from extensions.storage.storage_type import StorageType
from models.agent_app_instance import AgentAppInstance, AgentAppNodeBinding, AppInstanceStatus, Node
from services.agent_node_management_service import NodeNotBoundError, NodeNotFoundError, list_node_apps

logger = logging.getLogger(__name__)

SNAPSHOT_KEY_ROOT = "agent-workspace-backup"
_SNAPSHOT_SUFFIX = ".tar.zst"
_DEFAULT_RETAIN_COUNT = 24  # 契约 §4 缺省值;env 键定义在节点侧,控制面只读存在值


# ─────────────── service-layer errors (controller maps to agent 域 HTTP 错误) ───────────────


class WorkspaceBackupError(Exception):
    """Base class for workspace-backup failures. Carries the stable wire code."""

    error_code = "node_backup_failed"


class BackupNotEnabledError(WorkspaceBackupError):
    error_code = "backup_not_enabled"


class BackupInProgressError(WorkspaceBackupError):
    error_code = "backup_in_progress"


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


# ─────────────── §3.1 快照列表(Console 直连 OSS) ───────────────


def list_snapshots(session: Session, *, node_id: str, app_id: str, role: str) -> dict[str, Any]:
    """List the (node, app, role) snapshot prefix, newest first, capped at the retain count.

    ``snapshot_key`` values are logical keys (``JDCLOUD_OSS_PATH`` folder stripped) — the
    caller/frontend 透传口径. Missing credentials yield ``enabled=false`` + an empty list.
    """
    _require_node(session, node_id)
    _require_app_binding(session, node_id=node_id, app_id=app_id)
    if not jdcloud_oss_configured():
        return {"enabled": False, "snapshots": []}

    storage = build_oss_storage()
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

    snapshots.sort(key=itemgetter("time"), reverse=True)
    retain_count = int(getattr(dify_config, "AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT", _DEFAULT_RETAIN_COUNT) or 0)
    if retain_count > 0:
        snapshots = snapshots[:retain_count]
    return {"enabled": True, "snapshots": snapshots}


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
    if instance is not None and instance.status != AppInstanceStatus.STOPPED:
        raise ContainerRunningError(f"instance for app {app_id}/{role} is {instance.status}; stop it first")

    client = build_node_client(node.internal_url or "")
    try:
        result = client.restore_workspace_backup(
            RuntimeInstanceKey(app_id=app_id, role=role),
            snapshot_key=snapshot_key,
        )
    except Exception as error:
        raise node_error_to_service_error(error) from error
    return {
        "restored": bool(result.get("restored", True)),
        "repaired_files": result.get("repaired_files") or [],
    }


# ─────────────── §3.3 节点级一键备份(编排 fan-out) ───────────────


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
        for instance in session.scalars(
            select(AgentAppInstance).where(AgentAppInstance.node_id == node_id)
        )
    }

    client = build_node_client(node.internal_url or "")
    results: list[dict[str, Any]] = []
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
                entry.update(
                    {
                        "snapshot_key": payload.get("snapshot_key"),
                        "size_bytes": payload.get("size_bytes"),
                        "time": payload.get("time"),
                    }
                )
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
    return {"results": results}

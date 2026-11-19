"""Deletion-time runtime cleanup for Agent Apps (方案甲: 保障删除完成).

Replaces the best-effort ``remove_app_and_related_data_task`` node-runtime path
(which gave up after ``max_retries=3`` and silently left orphan dirs + OSS snapshots
behind). The model here is a *durable intent + guaranteed, bounded drain*:

1. ``mark_app_instances_deleting`` flips the app's runtime rows to ``DELETING`` in the
   same transaction as ``delete_app`` — the intent is durable, not a fire-and-forget task.
2. ``reconcile_deleting_app_instances`` (periodic sweep) drains those rows:
   - reachable node → node ``/destroy`` rmtrees the dir (fix #1 fallback path);
   - node rebound / unbound / row gone → finalize without a pointless destroy;
   - node merely down → retry next sweep, but never past a bounded age.
   On finalize it also deletes that (app, role)'s OSS snapshots + ledger rows.
"""

from __future__ import annotations

import logging
import posixpath
from typing import Any

from sqlalchemy import delete as sa_delete, select, update
from sqlalchemy.orm import Session

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import (
    AgentAppInstance,
    AgentWorkspaceBackupSnapshot,
    AppInstanceStatus,
    Node,
)
from services.agent_workspace_backup_service import (
    build_oss_storage,
    expected_snapshot_prefix,
    jdcloud_oss_configured,
)

logger = logging.getLogger(__name__)

# 兜底终止窗口: 节点只短暂不可达时重试, 超龄则按"事实失联"结案, 绝不无限等待。
_DEFAULT_DRAIN_MAX_AGE_SECONDS = 72 * 3600


def mark_app_instances_deleting(app_id: str, *, session: Session) -> int:
    """Flip all of an app's runtime instances to ``DELETING`` (durable intent).

    Called synchronously inside ``delete_app`` before the app row is dropped, so the
    deletion intent survives a node-outage window and is drained by the reconcile
    sweep instead of a best-effort celery task that can give up.
    """
    result = session.execute(
        update(AgentAppInstance)
        .where(
            AgentAppInstance.app_id == app_id,
            AgentAppInstance.status != AppInstanceStatus.DELETING,
        )
        .values(status=AppInstanceStatus.DELETING)
    )
    return getattr(result, "rowcount", 0) or 0


def _new_node_client(internal_url: str) -> NodeAgentClient:
    return NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url)


def _delete_backup_artifacts(session: Session, *, node_id: str, app_id: str, role: str) -> None:
    """Best-effort deletion of one (node, app, role)'s OSS snapshots + ledger rows.

    OSS deletions never block the finalize — a lingering snapshot is less harmful than a
    stuck DELETING row (the restore-list self-heal prunes stale ledger rows separately).
    """
    if jdcloud_oss_configured():
        try:
            storage = build_oss_storage()
            logical_prefix = expected_snapshot_prefix(node_id=node_id, app_id=app_id, role=role)
            physical_prefix = posixpath.join(storage.folder, logical_prefix) if storage.folder else logical_prefix
            request: dict[str, Any] = {"Bucket": storage.bucket_name, "Prefix": physical_prefix, "MaxKeys": 1000}
            while True:
                page = storage.client.list_objects_v2(**request)
                for item in page.get("Contents", []):
                    key = item.get("Key")
                    if isinstance(key, str):
                        try:
                            storage.client.delete_object(Bucket=storage.bucket_name, Key=key)
                        except Exception:
                            logger.warning("backup artifact OSS delete failed for %s", key, exc_info=True)
                if not page.get("IsTruncated"):
                    break
                token = page.get("NextContinuationToken")
                if not token:
                    break
                request["ContinuationToken"] = token
        except Exception:
            logger.warning("backup artifact OSS listing failed for %s/%s/%s", node_id, app_id, role, exc_info=True)
    session.execute(
        sa_delete(AgentWorkspaceBackupSnapshot).where(
            AgentWorkspaceBackupSnapshot.node_id == node_id,
            AgentWorkspaceBackupSnapshot.app_id == app_id,
        )
    )


def _finalize_instance(session: Session, *, node_id: str, app_id: str, role, instance_id, reason: str) -> None:
    _delete_backup_artifacts(session, node_id=node_id, app_id=app_id, role=role.value)
    session.execute(sa_delete(AgentAppInstance).where(AgentAppInstance.id == instance_id, AgentAppInstance.app_id == app_id))
    logger.info("deleting instance finalized (%s): node=%s app=%s role=%s", reason, node_id, app_id, role.value)


def _drain_one(session: Session, *, instance: AgentAppInstance, max_age_seconds: int) -> bool:
    """Attempt to drain one DELETING instance; returns True when finalized this tick."""
    node = session.get(Node, instance.node_id)
    role = instance.runtime_role
    key = RuntimeInstanceKey(app_id=instance.app_id, role=role)
    age_seconds = int((naive_utc_now() - instance.updated_at).total_seconds()) if instance.updated_at else 0

    def finalize(reason: str) -> bool:
        _finalize_instance(session, node_id=instance.node_id, app_id=instance.app_id, role=role, instance_id=instance.id, reason=reason)
        return True

    if node is None or not node.internal_url:
        return finalize("node-unbound")

    if age_seconds > max_age_seconds:
        logger.warning(
            "deleting instance drain age %ds > %ds; finalizing: node=%s app=%s role=%s",
            age_seconds, max_age_seconds, instance.node_id, instance.app_id, role.value,
        )
        return finalize("age-expired")

    try:
        _new_node_client(node.internal_url).destroy(key, instance_id=str(instance.id), generation=instance.generation)
        return finalize("destroyed")
    except Exception as error:
        logger.warning(
            "deleting instance drain retry: node=%s app=%s role=%s error=%s",
            instance.node_id, instance.app_id, role.value, error,
        )
        return False


def reconcile_deleting_app_instances(
    *, app_id: str | None = None, max_age_seconds: int = _DEFAULT_DRAIN_MAX_AGE_SECONDS, limit: int = 100
) -> int:
    """Drain durable ``DELETING`` instances; returns the number finalized this pass.

    Bounded: a pass never touches more than ``limit`` rows; each row either finalizes or
    is left (with its updated_at untouched) for the next tick — no infinite retry.
    ``app_id`` scopes one fast-path drain (the delete task); the periodic sweep calls it
    unscoped as the backstop.
    """
    filters = [AgentAppInstance.status == AppInstanceStatus.DELETING]
    if app_id is not None:
        filters.append(AgentAppInstance.app_id == app_id)
    with session_factory.create_session() as session:
        rows = list(session.scalars(select(AgentAppInstance).where(*filters).limit(limit)))
    finalized = 0
    for instance in rows:
        with session_factory.create_session() as session:
            row = session.get(AgentAppInstance, instance.id)
            if row is None or row.status != AppInstanceStatus.DELETING:
                continue
            if _drain_one(session, instance=row, max_age_seconds=max_age_seconds):
                session.commit()
                finalized += 1
    return finalized

"""Worker task for the app-deletion runtime drain (方案甲: 保障删除完成).

周期性收敛所有 DELETING 状态实例 (删 app 后同步标记, remove_app_and_related_data_task
未排空的也兜底), 带终止条件(节点已换/超龄结案), 保证排空而非"重试几轮就放弃"。
"""

from __future__ import annotations

from celery import shared_task

from configs import dify_config
from services.agent_app_deletion_cleanup import reconcile_deleting_app_instances


@shared_task(queue="app_deletion")
def reconcile_deleting_app_instances_task() -> int:
    """Drain every durable DELETING app instance (bounded per pass)."""
    return reconcile_deleting_app_instances(
        max_age_seconds=int(getattr(dify_config, "AGENT_APP_DELETION_RECONCILE_MAX_AGE_SECONDS", 72 * 3600))
    )

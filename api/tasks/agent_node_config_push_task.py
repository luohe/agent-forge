"""Agent Node self-config push retry (A 方案下发 config_dirty 按需重推).

每次 self-config 变更(offline/online/bind/unbind)都同步推一次; 推送失败会把
``nodes.config_dirty`` 留在 1, 本任务只扫这些脏行再推 —— 彻底取代节点侧周期
config-pull, 平时(无脏行)零流量。每个脏节点每次 tick 至多推一次, 失败保持脏
标记留给下一 tick。
"""

from __future__ import annotations

import logging

from celery import shared_task
from sqlalchemy import select

from core.db.session_factory import session_factory
from models.agent_app_instance import Node
from services.agent_node_self_config import push_self_config

logger = logging.getLogger(__name__)


@shared_task(queue="agent_app")
def retry_dirty_node_configs() -> int:
    """Re-push self-config for every bound node still marked ``config_dirty``.

    Returns the number of nodes successfully re-pushed. Never raises for a single
    unreachable node — the HTTP push is already best-effort and keeps the flag set.
    """
    with session_factory.create_session() as session:
        dirty = list(
            session.scalars(
                select(Node).where(
                    Node.config_dirty.is_(True),
                    Node.physical_node_id.isnot(None),
                    Node.internal_url.isnot(None),
                )
            )
        )
        pushed = 0
        for node in dirty:
            if push_self_config(node):
                node.config_dirty = False
                pushed += 1
        session.commit()
    if dirty:
        logger.info("agent node config push retry: dirty=%d pushed=%d", len(dirty), pushed)
    return pushed

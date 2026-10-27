"""按 conversation_key 反查最近一次活跃 session_id 的服务。

P1 实现读 ``WorkflowTriggerLog``(append-only 审计源,已含 session_id);
P3 可切换读 Session Catalog,接口对外不变。

详见 docs/action/需求开发/10-决策记录/trigger-session-continuity-decisions.md 决策 5。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Literal

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from models.trigger import WorkflowTriggerLog

logger = logging.getLogger(__name__)

# scope 字面量:P1 仅支持 trigger;P3 扩展 "chat"
ScopeType = Literal["trigger"]


def find_session_by_conversation_key(
    db_session: Session,
    *,
    scope: ScopeType,
    conversation_key: str,
    tenant_id: str,
    app_id: str,
    within_seconds: int,
) -> str | None:
    """按 conversation_key 反查最近活跃(running|succeeded)的 session_id。

    窄锁模型(决策 6 修订):bridge 在锁内以 RUNNING 状态提交锚点行后立即放锁,
    并发后继必须在锚点 run 尚未 succeeded 时就能看到该分配 —— 因此反查包含
    ``running``;窗口与排序取 ``coalesce(finished_at, created_at)``(running 行
    尚无 finished_at)。

    conversation_key 必须是**命名空间化的唯一键**,由 ConversationKeyResolver 生成;
    命名空间已隐含 trigger 边界(如 "trigger:<tid>" / "webhook:<tid>:xxx" / "<provider>::<tid>::<key>"),
    因此本函数无需额外的 trigger_id 过滤。

    :param db_session: SQLAlchemy sync session(与 bridge 同事务)
    :param scope: 仅 "trigger"(P1)
    :param conversation_key: namespaced key
    :param tenant_id / app_id: 多租户/多 app 隔离
    :param within_seconds: 反查窗口秒数
    :return: 最近一次的 session_id;若无匹配返回 None
    """
    if scope != "trigger":
        logger.warning("find_session_by_conversation_key: unsupported scope %r", scope)
        return None
    if not conversation_key:
        return None

    cutoff = naive_utc_now() - timedelta(seconds=within_seconds)
    active_at = func.coalesce(WorkflowTriggerLog.finished_at, WorkflowTriggerLog.created_at)

    stmt = (
        select(WorkflowTriggerLog.session_id)
        .where(
            WorkflowTriggerLog.tenant_id == tenant_id,
            WorkflowTriggerLog.app_id == app_id,
            WorkflowTriggerLog.conversation_key == conversation_key,
            WorkflowTriggerLog.status.in_(["running", "succeeded"]),
            active_at >= cutoff,
        )
        .order_by(desc(active_at))
        .limit(1)
    )
    row = db_session.execute(stmt).first()
    if not row:
        return None
    return row[0]

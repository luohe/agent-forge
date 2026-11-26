"""Schedule trigger dispatch: poll a plan, resolve the tenant owner, and start one
system-triggered Agent Session run via the shared bridge.

The previous stub raised ``NotImplementedError`` because the AgentForge runtime did
not yet support scheduled agent execution; the shared bridge
(``SystemTriggeredSessionService``) now provides that entry point, so this task does
the real work: it resolves a due ``WorkflowSchedulePlan`` to its tenant owner and
hands the bridge a ``TriggerContext`` carrying schedule metadata (never
Claude-facing content).

trigger-session-continuity P1: conversation_key 由 ConversationKeyResolver 解析,
session_id 与 login_binding prepare/cleanup 全部移交 bridge。
"""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models import App
from models.trigger import AppTrigger, WorkflowSchedulePlan
from services.agent_runtime_composition import build_system_triggered_session_service
from services.conversation_key_resolver import resolver as conversation_key_resolver
from services.system_triggered_session_service import (
    CeleryMeta,
    TriggerContext,
    _resolve_tenant_owner,
    trigger_messages,
)

logger = logging.getLogger(__name__)


@shared_task(queue="triggered_workflow_dispatcher", bind=True)
def run_schedule_trigger(self, schedule_id: str) -> None:
    """Resolve a due schedule to its tenant owner and run one session via the bridge.

    The bridge owns principal construction, conversation_key → session_id 反查,
    login_binding prepare/cleanup, blocking consumption and the audit write.
    This task resolves ``plan -> app -> owner`` and builds the ``TriggerContext``
    (schedule-only metadata); owner resolution reuses the bridge
    ``_resolve_tenant_owner`` (fixed tenant owner, no admin fallback), so a
    missing/disabled owner raises ``principal_unavailable`` before the bridge runs.
    """
    with session_factory.create_session() as session:
        plan = session.scalar(select(WorkflowSchedulePlan).where(WorkflowSchedulePlan.id == schedule_id))
        if plan is None:
            return
        app = session.get(App, plan.app_id)
        if app is None:
            return
        owner = _resolve_tenant_owner(session, app.tenant_id)
        trigger = session.scalar(
            select(AppTrigger)
            .where(
                AppTrigger.tenant_id == app.tenant_id,
                AppTrigger.source_id == plan.id,
            )
            .limit(1)
        )

    conversation_key, continuity_window = _resolve_conversation_key_for_schedule(trigger)

    metadata: dict[str, Any] = {
        "schedule_id": schedule_id,
        "cron_expression": plan.cron_expression,
        "timezone": plan.timezone,
        "triggered_at": naive_utc_now().isoformat(),
        # bridge advisory lock + login_binding prepare 都依赖 trigger_id
        "trigger_id": trigger.id if trigger else "",
    }
    prompt = plan.prompt if isinstance(plan.prompt, str) else ""
    # 定时触发没有独立事件体：首条消息是提示词，同一 session 后续只发一句续接提示。
    text, resume_text = trigger_messages(instruction=prompt, payload="")
    context = TriggerContext(
        trigger_type="schedule",
        text=text,
        metadata=metadata,
        session_id=None,  # session_id 由 bridge 统一决定(resume / 新建)
        conversation_key=conversation_key,
        continuity_window_seconds=continuity_window,
        timeout=dify_config.SCHEDULE_TRIGGER_TIMEOUT,
        resume_text=resume_text,
    )
    celery_meta = CeleryMeta(
        task_id=self.request.id,
        queue_name=self.request.delivery_info["routing_key"],
        retry_count=self.request.retries,
    )

    build_system_triggered_session_service().run(app, owner, context, celery_meta=celery_meta)


def _resolve_conversation_key_for_schedule(trigger: AppTrigger | None) -> tuple[str | None, int]:
    """schedule 源的 conversation_key 解析。

    schedule 没有 webhook body/header,只能是 trigger 主线模式或 None。
    """
    if trigger is None:
        return None, 1800
    window = trigger.continuity_window_seconds or 1800
    key = conversation_key_resolver.resolve(
        trigger_id=trigger.id,
        trigger_type="schedule",
        conversation_key_mode=trigger.conversation_key_mode,
    )
    return key, window

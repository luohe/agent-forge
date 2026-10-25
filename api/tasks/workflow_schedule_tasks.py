"""Schedule trigger dispatch: poll a plan, resolve the tenant owner, and start one
system-triggered Agent Session run via the shared bridge.

The previous stub raised ``NotImplementedError`` because the AgentForge runtime did
not yet support scheduled agent execution; the shared bridge
(``SystemTriggeredSessionService``) now provides that entry point, so this task does
the real work: it resolves a due ``WorkflowSchedulePlan`` to its tenant owner and
hands the bridge a ``TriggerContext`` carrying schedule metadata (never
Claude-facing content).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models import App
from models.trigger import AppTrigger, WorkflowSchedulePlan
from services.agent_runtime_composition import build_system_triggered_session_service
from services.system_triggered_session_service import (
    CeleryMeta,
    TriggerContext,
    _resolve_tenant_owner,
)
from services.trigger.trigger_login_binding_crypto_service import (
    cleanup_run_scoped_keys,
    prepare_for_run,
)

logger = logging.getLogger(__name__)


@shared_task(queue="triggered_workflow_dispatcher", bind=True)
def run_schedule_trigger(self, schedule_id: str) -> None:
    """Resolve a due schedule to its tenant owner and run one session via the bridge.

    The bridge owns principal construction, blocking consumption and the audit
    write. This task resolves ``plan -> app -> owner`` and builds the
    ``TriggerContext`` (schedule-only metadata); owner resolution reuses the bridge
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

    # 在 task 入口预生成 session_id (供 prepare_for_run + TriggerContext 共享)
    session_id = str(uuid4())

    # 决策 3 R2 + 决策 6: 解 KEK 写 Redis 键; skipped 不阻塞 bridge
    login_binding_audit: dict[str, Any] | None = None
    if trigger is not None:
        try:
            prepare_result = prepare_for_run(
                tenant_id=app.tenant_id,
                trigger_id=trigger.id,
                session_id=session_id,
            )
            if prepare_result.skipped:
                logger.warning(
                    "trigger %s 跳过 %d 个 binding 失效: %s",
                    trigger.id,
                    len(prepare_result.skipped),
                    [s.binding_id for s in prepare_result.skipped],
                )
            if prepare_result.ok or prepare_result.skipped:
                login_binding_audit = {
                    "active_count": prepare_result.active_count,
                    "skipped": [
                        {"binding_id": s.binding_id, "registered_domain": s.registered_domain, "reason": s.reason}
                        for s in prepare_result.skipped
                    ],
                }
        except Exception:
            # 业务保底(决策 3 双保险): prepare 失败不阻塞 trigger run
            logger.exception("prepare_for_run failed for schedule trigger %s", trigger.id)

    metadata: dict[str, Any] = {
        "schedule_id": schedule_id,
        "cron_expression": plan.cron_expression,
        "timezone": plan.timezone,
        "triggered_at": naive_utc_now().isoformat(),
    }
    if login_binding_audit is not None:
        metadata["login_binding_inject"] = login_binding_audit
    context = TriggerContext(
        trigger_type="schedule",
        text=plan.prompt,
        metadata=metadata,
        session_id=session_id,
        timeout=dify_config.SCHEDULE_TRIGGER_TIMEOUT,
    )
    celery_meta = CeleryMeta(
        task_id=self.request.id,
        queue_name=self.request.delivery_info["routing_key"],
        retry_count=self.request.retries,
    )

    try:
        build_system_triggered_session_service().run(app, owner, context, celery_meta=celery_meta)
    finally:
        if trigger is not None:
            try:
                cleanup_run_scoped_keys(
                    tenant_id=app.tenant_id,
                    trigger_id=trigger.id,
                    session_id=session_id,
                )
            except Exception:
                logger.exception("cleanup_run_scoped_keys failed for schedule trigger %s", trigger.id)

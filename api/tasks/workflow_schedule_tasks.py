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

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models import App
from models.trigger import WorkflowSchedulePlan
from services.agent_runtime_composition import build_system_triggered_session_service
from services.system_triggered_session_service import (
    CeleryMeta,
    TriggerContext,
    _resolve_tenant_owner,
)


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

    context = TriggerContext(
        trigger_type="schedule",
        text=plan.prompt,
        metadata={
            "schedule_id": schedule_id,
            "cron_expression": plan.cron_expression,
            "timezone": plan.timezone,
            "triggered_at": naive_utc_now().isoformat(),
        },
        session_id=None,
        timeout=dify_config.SCHEDULE_TRIGGER_TIMEOUT,
    )
    celery_meta = CeleryMeta(
        task_id=self.request.id,
        queue_name=self.request.delivery_info["routing_key"],
        retry_count=self.request.retries,
    )

    build_system_triggered_session_service().run(app, owner, context, celery_meta=celery_meta)
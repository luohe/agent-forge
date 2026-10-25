"""Webhook trigger dispatch: start one system-triggered Agent Session run async.

The inbound webhook controller no longer blocks on the Agent run; it extracts the
payload, validates the trigger, dispatches this Celery task, and returns 202
immediately. This task re-resolves the trigger identity from ``webhook_id`` (the
payload was handed over as serialized JSON), builds the ``TriggerContext``, and
reuses the shared bridge to run and audit one blocking session — exactly the
schedule path's responsibility, for webhooks.

The task carries no retry policy: a failed run is recorded as a FAILED
``WorkflowTriggerLog`` row and left for the operator to inspect, matching the
``run_schedule_trigger`` behavior.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from uuid import uuid4

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models import App
from models.trigger import AppTrigger, WorkflowWebhookTrigger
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


@shared_task(queue="triggered_workflow_dispatcher", bind=True, max_retries=3, default_retry_delay=30)
def run_webhook_trigger(self, webhook_id: str, body: dict[str, Any], query_params: dict[str, Any]) -> None:
    """Resolve a webhook trigger to its tenant owner and run one session via the bridge.

    The controller already validated the trigger (existence / enabled / rate-limit)
    and extracted the payload before dispatching. This task re-resolves the trigger
    and its owning app, reconstructs the webhook business text from the handed-over
    ``body``/``query_params``, and reuses ``SystemTriggeredSessionService.run`` to
    consume the run and write the audit row.

    A failed Agent run is retried up to ``max_retries`` times with a 30s delay; only
    the final exhausted attempt writes the FAILED audit row (``log_failure`` is armed
    only on the last attempt). Intermediate attempts leave no audit trace.
    """
    with session_factory.create_session() as session:
        webhook_trigger = session.scalar(
            select(WorkflowWebhookTrigger).where(WorkflowWebhookTrigger.webhook_id == webhook_id).limit(1)
        )
        if webhook_trigger is None:
            logger.warning("Webhook trigger vanished before dispatch: %s", webhook_id)
            return
        app = session.get(App, webhook_trigger.app_id)
        if app is None:
            logger.warning("App gone for webhook %s", webhook_id)
            return
        owner = _resolve_tenant_owner(session, app.tenant_id)
        trigger = session.scalar(
            select(AppTrigger)
            .where(
                AppTrigger.tenant_id == app.tenant_id,
                AppTrigger.source_id == webhook_trigger.id,
            )
            .limit(1)
        )

    # 在 task 入口预生成 session_id (供 prepare_for_run + TriggerContext 共享),
    # bridge 不会再自动重建 — 这保证 login_binding run_binding 键挂在最终 session 上。
    session_id = str(uuid4())

    # 决策 3 R2 + 决策 6: 在调 run() 之前解 KEK 写两类 Redis 键; 失败的 binding 列入
    # skipped 不阻塞 bridge。无 trigger_binding 时 prepare_for_run 立即返回 ok=False。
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
            logger.exception("prepare_for_run failed for webhook trigger %s", trigger.id)

    prompt = webhook_trigger.prompt or ""
    text = f"{prompt}\n\n" if prompt else ""
    text += json.dumps({"query": dict(query_params), "body": body}, ensure_ascii=False)
    metadata: dict[str, Any] = {
        "webhook_id": webhook_id,
        "query_params": query_params,
        "triggered_at": naive_utc_now().isoformat(),
    }
    if login_binding_audit is not None:
        metadata["login_binding_inject"] = login_binding_audit
    context = TriggerContext(
        trigger_type="webhook",
        text=text,
        metadata=metadata,
        session_id=session_id,
        timeout=dify_config.WEBHOOK_TRIGGER_TIMEOUT,
    )
    celery_meta = CeleryMeta(
        task_id=self.request.id,
        queue_name=self.request.delivery_info["routing_key"],
        retry_count=self.request.retries,
    )

    is_last_attempt = self.request.retries >= self.max_retries
    try:
        result = build_system_triggered_session_service().run(
            app, owner, context, celery_meta=celery_meta, log_failure=is_last_attempt
        )
    finally:
        if trigger is not None:
            try:
                cleanup_run_scoped_keys(
                    tenant_id=app.tenant_id,
                    trigger_id=trigger.id,
                    session_id=session_id,
                )
            except Exception:
                logger.exception("cleanup_run_scoped_keys failed for webhook trigger %s", trigger.id)
    if result.status != "succeeded" and not is_last_attempt:
        raise self.retry(countdown=30)

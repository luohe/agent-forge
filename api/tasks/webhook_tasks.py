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

trigger-session-continuity P1: conversation_key 由 ConversationKeyResolver 解析
(支持 webhook extractor DSL);session_id 与 login_binding prepare/cleanup 全部
移交 bridge。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from celery import shared_task
from sqlalchemy import select

from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models import App
from models.trigger import AppTrigger, WorkflowWebhookTrigger
from services.agent_runtime_composition import build_system_triggered_session_service
from services.conversation_key_resolver import resolver as conversation_key_resolver
from services.system_triggered_session_service import (
    CeleryMeta,
    TriggerContext,
    _resolve_tenant_owner,
    trigger_messages,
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

    conversation_key, continuity_window = _resolve_conversation_key_for_webhook(
        trigger, body=body, query_params=query_params
    )

    prompt = webhook_trigger.prompt if isinstance(webhook_trigger.prompt, str) else ""
    payload = json.dumps({"query": dict(query_params), "body": body}, ensure_ascii=False)
    # 提示词只进新 session 的首条消息；同一 session 续接时只带本次请求体。
    text, resume_text = trigger_messages(instruction=prompt, payload=payload)
    metadata: dict[str, Any] = {
        "webhook_id": webhook_id,
        "query_params": query_params,
        "triggered_at": naive_utc_now().isoformat(),
        # bridge advisory lock + login_binding prepare 都依赖 trigger_id
        "trigger_id": trigger.id if trigger else "",
    }
    context = TriggerContext(
        trigger_type="webhook",
        text=text,
        metadata=metadata,
        session_id=None,  # session_id 由 bridge 统一决定(resume / 新建)
        conversation_key=conversation_key,
        continuity_window_seconds=continuity_window,
        timeout=dify_config.WEBHOOK_TRIGGER_TIMEOUT,
        resume_text=resume_text,
    )
    celery_meta = CeleryMeta(
        task_id=self.request.id,
        queue_name=self.request.delivery_info["routing_key"],
        retry_count=self.request.retries,
    )

    is_last_attempt = self.request.retries >= self.max_retries
    result = build_system_triggered_session_service().run(
        app, owner, context, celery_meta=celery_meta, log_failure=is_last_attempt
    )
    if result.status != "succeeded" and not is_last_attempt:
        raise self.retry(countdown=30)


def _resolve_conversation_key_for_webhook(
    trigger: AppTrigger | None,
    *,
    body: dict[str, Any],
    query_params: dict[str, Any],
) -> tuple[str | None, int]:
    """webhook 源的 conversation_key 解析。

    支持 ``conversation_key_extractor`` DSL(jsonpath chain 从 body/query/header 抽取),
    以及 trigger 主线模式;headers 当前 task payload 未透传,置 None。
    """
    if trigger is None:
        return None, 1800
    window = trigger.continuity_window_seconds or 1800
    key = conversation_key_resolver.resolve(
        trigger_id=trigger.id,
        trigger_type="webhook",
        conversation_key_mode=trigger.conversation_key_mode,
        conversation_key_extractor=trigger.conversation_key_extractor,
        webhook_body=body,
        webhook_query=query_params,
        webhook_headers=None,  # P1 task payload 不带 headers;后续如需,在 controller 透传
    )
    return key, window

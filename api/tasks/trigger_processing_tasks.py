"""
Celery tasks for async trigger processing.

These tasks handle trigger workflow execution asynchronously
to avoid blocking the main request thread.
"""

import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from celery import shared_task

from configs import dify_config
from core.db.session_factory import session_factory
from core.plugin.entities.plugin_daemon import CredentialType
from core.plugin.entities.request import TriggerConversation, TriggerInvokeEventResponse
from core.plugin.impl.exc import PluginInvokeError
from core.trigger.debug.event_bus import TriggerDebugEventBus
from core.trigger.debug.events import PluginTriggerDebugEvent, build_plugin_pool_key
from core.trigger.entities.entities import TriggerProviderEntity
from core.trigger.provider import PluginTriggerProviderController
from core.trigger.trigger_manager import TriggerManager
from enums.quota_type import QuotaType
from models import App
from models.provider_ids import TriggerProviderID
from models.trigger import AppTrigger, TriggerSubscription
from services.agent_runtime_composition import build_system_triggered_session_service
from services.conversation_key_resolver import resolver as conversation_key_resolver
from services.errors.app import QuotaExceededError
from services.quota_service import QuotaService, unlimited
from services.system_triggered_session_service import (
    TRIGGER_FIRE_CUE,
    AgentServiceRunError,
    TriggerContext,
    _resolve_tenant_owner,
)
from services.trigger.app_trigger_service import AppTriggerService
from services.trigger.trigger_provider_service import TriggerProviderService
from services.trigger.trigger_request_service import TriggerHttpRequestCachingService
from services.trigger.trigger_subscription_operator_service import TriggerSubscriptionOperatorService

logger = logging.getLogger(__name__)

_PLACEHOLDER_NOTE = "用户消息中的 JSON 是本次 event 字段，对应指令里的 {{event.字段名}}。"

# Use workflow queue for trigger processing
TRIGGER_QUEUE = "triggered_workflow_dispatcher"


def dispatch_trigger_debug_event(
    events: list[str],
    user_id: str,
    timestamp: int,
    request_id: str,
    subscription: TriggerSubscription,
) -> int:
    debug_dispatched = 0
    try:
        for event_name in events:
            pool_key: str = build_plugin_pool_key(
                name=event_name,
                tenant_id=subscription.tenant_id,
                subscription_id=subscription.id,
                provider_id=subscription.provider_id,
            )
            trigger_debug_event: PluginTriggerDebugEvent = PluginTriggerDebugEvent(
                timestamp=timestamp,
                user_id=user_id,
                name=event_name,
                request_id=request_id,
                subscription_id=subscription.id,
                provider_id=subscription.provider_id,
            )
            debug_dispatched += TriggerDebugEventBus.dispatch(
                tenant_id=subscription.tenant_id,
                event=trigger_debug_event,
                pool_key=pool_key,
            )
            logger.debug(
                "Trigger debug dispatched %d sessions to pool %s for event %s for subscription %s provider %s",
                debug_dispatched,
                pool_key,
                event_name,
                subscription.id,
                subscription.provider_id,
            )
        return debug_dispatched
    except Exception:
        logger.exception("Failed to dispatch to debug sessions")
        return 0


_EVENT_TEMPLATE_RE = re.compile(r"\{\{\s*event\.([\w.-]+)\s*\}\}")


def _render_prompt_template(template: str, variables: Mapping[str, Any]) -> str:
    """Fill ``{{event.xxx}}`` placeholders from the event's ``variables``.

    Each placeholder name is looked up as a top-level key of ``variables``
    (nesting is not modelled; provider events are flat). A missing key is left
    as-is rather than blanked, so a stale template never silently loses text.
    """

    def _replace(match: re.Match) -> str:
        key = match.group(1)
        value = variables.get(key, None)
        if value is None:
            return match.group(0)
        return str(value)

    return _EVENT_TEMPLATE_RE.sub(_replace, template)


def _referenced_event_snapshot(template: str, variables: Mapping[str, Any]) -> str:
    """JSON of the ``{{event.xxx}}`` values this template actually substitutes."""
    seen: list[str] = []
    for key in _EVENT_TEMPLATE_RE.findall(template):
        if key in variables and key not in seen:
            seen.append(key)
    if not seen:
        return ""
    return json.dumps({key: variables[key] for key in seen}, ensure_ascii=False)


def _standing_instruction(template: str) -> str:
    text = template.strip()
    if not text:
        return ""
    if _EVENT_TEMPLATE_RE.search(text):
        return f"{text}\n\n{_PLACEHOLDER_NOTE}"
    return text


def _plugin_trigger_messages(
    template: str,
    variables: Mapping[str, Any],
    event_text: Any,
) -> tuple[str, str]:
    """Return ``(user_message, system_instruction)`` for one plugin fire.

    The configured prompt stays on the system prompt. A blank template is
    ``""`` so a previously stored instruction is cleared. The user message
    carries the event body and the current ``{{event.xxx}}`` values, so a
    later fire does not depend on the first message surviving compaction.
    """
    instruction = _standing_instruction(template)
    body = event_text.strip() if isinstance(event_text, str) else ""
    snapshot = _referenced_event_snapshot(template, variables)
    if body and snapshot:
        return f"{body}\n\n{snapshot}", instruction
    if body:
        return body, instruction
    if snapshot:
        return snapshot, instruction
    if instruction:
        return TRIGGER_FIRE_CUE, instruction
    # A bound agent without a prompt falls back to the raw event payload,
    # so a blank template never yields an empty Agent input.
    return json.dumps(dict(variables), ensure_ascii=False), ""


def dispatch_triggered_workflow(
    user_id: str,
    subscription: TriggerSubscription,
    event_name: str,
    request_id: str,
) -> int:
    """Dispatch a plugin trigger event to the bound Agent sessions.

    One subscription broadcasts to every enabled agent binding (``AppTrigger``
    row with ``trigger_type=plugin``). For each binding this task:

    1. resolves the owning app and tenant owner,
    2. invokes the provider trigger event to obtain ``variables`` + ``cancelled``,
    3. renders the binding's editable ``prompt`` template against those variables,
    4. builds a ``TriggerContext(trigger_type="plugin")`` and runs one blocking
       Agent Session via the shared bridge.
    """
    request = TriggerHttpRequestCachingService.get_request(request_id)
    payload = TriggerHttpRequestCachingService.get_payload(request_id)

    subscribers: list[AppTrigger] = TriggerSubscriptionOperatorService.get_subscriber_triggers(
        tenant_id=subscription.tenant_id, subscription_id=subscription.id, event_name=event_name
    )
    if not subscribers:
        logger.warning(
            "No bound agents for trigger event '%s' in subscription '%s'",
            event_name,
            subscription.id,
        )
        return 0

    provider_controller: PluginTriggerProviderController = TriggerManager.get_trigger_provider(
        tenant_id=subscription.tenant_id, provider_id=TriggerProviderID(subscription.provider_id)
    )
    trigger_entity: TriggerProviderEntity = provider_controller.entity

    # One scope per binding: quota is reserved per tenant, then each binding
    # invokes the provider and runs its own session. Reusing the same request +
    # payload + provider entity across bindings avoids repeated decryption.
    dispatched_count = 0
    for app_trigger in subscribers:
        quota_charge = unlimited()
        try:
            quota_charge = QuotaService.reserve(QuotaType.TRIGGER, subscription.tenant_id)
        except QuotaExceededError:
            AppTriggerService.mark_tenant_triggers_rate_limited(subscription.tenant_id)
            logger.info("Tenant %s rate limited, skipping plugin trigger %s", subscription.tenant_id, app_trigger.id)
            return dispatched_count

        with session_factory.create_session() as session:
            app_model = session.get(App, app_trigger.app_id)
            if app_model is None:
                quota_charge.refund()
                logger.error("App gone for plugin trigger %s (app %s)", app_trigger.id, app_trigger.app_id)
                continue
            try:
                owner = _resolve_tenant_owner(session, app_model.tenant_id)
            except AgentServiceRunError as exc:
                quota_charge.refund()
                logger.warning(
                    "No tenant owner for plugin trigger %s (tenant %s): %s",
                    app_trigger.id,
                    app_model.tenant_id,
                    exc,
                )
                continue

        try:
            invoke_response: TriggerInvokeEventResponse = TriggerManager.invoke_trigger_event(
                tenant_id=subscription.tenant_id,
                user_id=user_id,
                provider_id=TriggerProviderID(subscription.provider_id),
                event_name=event_name,
                parameters={},
                credentials=subscription.credentials,
                credential_type=CredentialType.of(subscription.credential_type),
                subscription=subscription.to_entity(),
                request=request,
                payload=payload,
            )
        except PluginInvokeError as exc:
            quota_charge.refund()
            logger.exception(
                "Plugin invoke failed for app %s (event %s): %s",
                app_trigger.app_id,
                event_name,
                exc.to_user_friendly_error(plugin_name=trigger_entity.identity.name),
            )
            continue
        except Exception:
            quota_charge.refund()
            logger.exception("Failed to invoke trigger event for app %s", app_trigger.app_id)
            continue

        if invoke_response.cancelled:
            quota_charge.refund()
            logger.info("Trigger ignored for app %s with trigger event %s", app_trigger.app_id, event_name)
            continue

        variables = dict(invoke_response.variables or {})
        # daemon 未知字段透传兜底(2026-10-29 实测):当前 Go daemon 会丢弃
        # TriggerInvokeEventResponse.conversation,允许插件把锚点放进 reserved
        # variables key "__conversation__" 代传。这里 pop 出并还原为 TriggerConversation,
        # 保证 reserved key 不进 event_variables 元数据、不进提示词渲染。
        piggyback_conv = variables.pop("__conversation__", None)
        # 同族 reserved key "__event_text__":插件设定"应随提示词一起给 agent 看的
        # 事件正文",这里在模板渲染后拼接于末尾——提示词保持纯指令文本,不需要
        # 手写 {{event.xxx}} 占位符;pop 保证不进 event_variables 元数据。
        plugin_event_text = variables.pop("__event_text__", None)
        text, instruction = _plugin_trigger_messages(
            app_trigger.prompt or "",
            variables,
            plugin_event_text,
        )

        # trigger-session-continuity P1: 由 ConversationKeyResolver 统一仲裁
        # 优先级: plugin 自治 > webhook extractor > trigger 主线 > None。
        # plugin 自治时插件决定 conversation_key,平台仅做 provider + trigger 命名空间。
        plugin_conv = invoke_response.conversation
        if plugin_conv is None and isinstance(piggyback_conv, Mapping) and piggyback_conv.get("key"):
            plugin_conv = TriggerConversation(
                key=str(piggyback_conv["key"]),
                metadata=dict(piggyback_conv.get("metadata") or {}),
            )
        conversation_key = conversation_key_resolver.resolve(
            trigger_id=app_trigger.id,
            trigger_type="plugin",
            provider_name=trigger_entity.identity.name if trigger_entity else None,
            conversation_key_mode=app_trigger.conversation_key_mode,
            plugin_conversation_key=plugin_conv.key if plugin_conv else None,
            plugin_continue_hint=plugin_conv.continue_hint if plugin_conv else True,
        )
        continuity_window = app_trigger.continuity_window_seconds or 1800

        metadata: dict[str, Any] = {
            "provider_id": subscription.provider_id,
            "endpoint_id": subscription.endpoint_id,
            "event_name": event_name,
            "subscription_id": subscription.id,
            "event_variables": variables,
            # bridge advisory lock + login_binding prepare 都依赖 trigger_id
            "trigger_id": app_trigger.id,
        }
        context = TriggerContext(
            trigger_type="plugin",
            text=text,
            metadata=metadata,
            session_id=None,  # session_id 由 bridge 统一决定(resume / 新建)
            conversation_key=conversation_key,
            continuity_window_seconds=continuity_window,
            timeout=dify_config.PLUGIN_TRIGGER_TIMEOUT,
            instruction=instruction,
        )

        try:
            result = build_system_triggered_session_service().run(app_model, owner, context)
        except Exception:
            quota_charge.refund()
            logger.exception("Failed to run Agent session for plugin trigger %s", app_trigger.id)
            continue

        dispatched_count += 1
        logger.info(
            "Dispatched plugin trigger %s to app %s: session %s (%s)",
            app_trigger.id,
            app_trigger.app_id,
            result.session_id,
            result.status,
        )

    return dispatched_count


def dispatch_triggered_workflows(
    user_id: str,
    events: list[str],
    subscription: TriggerSubscription,
    request_id: str,
) -> int:
    dispatched_count = 0
    for event_name in events:
        try:
            dispatched_count += dispatch_triggered_workflow(
                user_id=user_id,
                subscription=subscription,
                event_name=event_name,
                request_id=request_id,
            )
        except Exception:
            logger.exception(
                "Failed to dispatch trigger '%s' for subscription %s and provider %s. Continuing...",
                event_name,
                subscription.id,
                subscription.provider_id,
            )
            # Continue processing other triggers even if one fails
            continue

    logger.info(
        "Completed async trigger dispatching: processed %d/%d triggers for subscription %s and provider %s",
        dispatched_count,
        len(events),
        subscription.id,
        subscription.provider_id,
    )
    return dispatched_count


@shared_task(queue=TRIGGER_QUEUE)
def dispatch_triggered_workflows_async(
    dispatch_data: Mapping[str, Any],
) -> Mapping[str, Any]:
    """
    Dispatch triggers asynchronously.

    Args:
        endpoint_id: Endpoint ID
        provider_id: Provider ID
        subscription_id: Subscription ID
        timestamp: Timestamp of the event
        triggers: List of triggers to dispatch
        request_id: Unique ID of the stored request

    Returns:
        dict: Execution result with status and dispatched trigger count
    """
    dispatch_params: Mapping[str, Any] = dispatch_data
    user_id = dispatch_params["user_id"]
    tenant_id = dispatch_params["tenant_id"]
    endpoint_id = dispatch_params["endpoint_id"]
    provider_id = dispatch_params["provider_id"]
    subscription_id = dispatch_params["subscription_id"]
    timestamp = dispatch_params["timestamp"]
    events = dispatch_params["events"]
    request_id = dispatch_params["request_id"]

    try:
        logger.info(
            "Starting trigger dispatching uid=%s, endpoint=%s, events=%s, req_id=%s, sub_id=%s, provider_id=%s",
            user_id,
            endpoint_id,
            events,
            request_id,
            subscription_id,
            provider_id,
        )

        subscription: TriggerSubscription | None = TriggerProviderService.get_subscription_by_id(
            tenant_id=tenant_id,
            subscription_id=subscription_id,
        )
        if not subscription:
            logger.error("Subscription not found: %s", subscription_id)
            return {"status": "failed", "error": "Subscription not found"}

        workflow_dispatched = dispatch_triggered_workflows(
            user_id=user_id,
            events=events,
            subscription=subscription,
            request_id=request_id,
        )

        debug_dispatched = dispatch_trigger_debug_event(
            events=events,
            user_id=user_id,
            timestamp=timestamp,
            request_id=request_id,
            subscription=subscription,
        )

        return {
            "status": "completed",
            "total_count": len(events),
            "workflows": workflow_dispatched,
            "debug_events": debug_dispatched,
        }

    except Exception as e:
        logger.exception(
            "Error in async trigger dispatching for endpoint %s data %s for subscription %s and provider %s",
            endpoint_id,
            dispatch_data,
            subscription_id,
            provider_id,
        )
        return {
            "status": "failed",
            "error": str(e),
        }

"""Console endpoints for configuring an app's trigger sources.

These routes expose the enable/disable surface and the schedule/webhook creation
paths that frontend ``trigger-card`` consumes. They are thin adapters: they parse
transport input, delegate to ``AppTriggerService`` / ``ScheduleService`` /
``WebhookService``, and serialize the ``AppTrigger`` row (plus joined webhook URL /
schedule plan fields) back to the client.

``AppTrigger.trigger_type`` is stored without the ``trigger-`` prefix (``"webhook"``/
``"schedule"``); the prefix is added only here for the wire contract. ``AppTrigger``
carries a ``source_id`` pointing at the owning source row, so each source has an
independent enable/disable status.
"""

from typing import Any, Literal
from uuid import UUID

from flask_restx import Resource
from pydantic import BaseModel, Field
from sqlalchemy import select
from werkzeug.exceptions import BadRequest, NotFound

from controllers.common.schema import register_schema_models
from controllers.console import console_ns
from controllers.console.app.wraps import get_app_model
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    edit_permission_required,
    rbac_permission_required,
    setup_required,
    with_current_tenant_id,
    with_current_user_id,
)
from core.workflow.nodes.trigger_schedule.entities import ScheduleConfig, SchedulePlanUpdate, VisualConfig
from core.workflow.nodes.trigger_schedule.exc import ScheduleConfigError, ScheduleNotFoundError
from extensions.ext_database import db
from fields.base import ResponseModel
from libs.helper import to_timestamp
from libs.login import login_required
from models.enums import AppTriggerStatus, AppTriggerType
from models.model import App
from models.trigger import AppTrigger, WorkflowSchedulePlan, WorkflowWebhookTrigger
from services.trigger.app_trigger_service import AppTriggerService
from services.trigger.plugin_trigger_service import PluginTriggerService
from services.trigger.schedule_service import ScheduleService
from services.trigger.webhook_service import WebhookService

# trigger_type wire literals (prefixed) vs. stored literals (unprefixed).
_WIRE_TRIGGER_TYPE = {
    AppTriggerType.WEBHOOK.value: "trigger-webhook",
    AppTriggerType.SCHEDULE.value: "trigger-schedule",
    AppTriggerType.PLUGIN.value: "trigger-plugin",
}


class TriggerEnablePayload(BaseModel):
    trigger_id: str = Field(..., description="Trigger ID")
    enable_trigger: bool = Field(..., description="Whether to enable the trigger")


class ScheduleCreatePayload(BaseModel):
    # cron mode: authoritative raw expression
    cron_expression: str | None = Field(default=None, description="Five-field cron expression")
    timezone: str = Field(default="UTC", description="Timezone for cron evaluation")
    # user-authored trigger title (falls back to the resolved cron expression when empty)
    title: str | None = Field(default=None, description="Schedule trigger title")
    # visual mode: resolved server-side into a cron expression via ScheduleService.visual_to_cron
    mode: Literal["cron", "visual"] = Field(default="cron", description="Authoring surface")
    frequency: Literal["hourly", "daily", "weekly", "monthly"] | None = Field(
        default=None, description="Visual-mode frequency"
    )
    visual_config: VisualConfig | None = Field(default=None, description="Visual-mode settings")
    prompt: str = Field(..., description="Agent instruction text (required)")


class ConversationStrategyMixin(BaseModel):
    """trigger-session-continuity P1: 会话策略字段(reusable across update payloads).

    三列一起持久化到 ``AppTrigger``,NULL 视为默认("none" / 1800s)。
    """

    conversation_key_mode: Literal["none", "trigger", "extract"] | None = Field(
        default=None,
        description=(
            'Conversation key mode: "none" (per-trigger-new) / "trigger" '
            '(one main thread) / "extract" (webhook jsonpath)'
        ),
    )
    conversation_key_extractor: dict[str, Any] | None = Field(
        default=None, description="Webhook extractor DSL {sources[], fallback, template?}"
    )
    continuity_window_seconds: int | None = Field(
        default=None, description="Reverse-lookup window, NULL treated as 1800"
    )


class ScheduleUpdatePayload(ConversationStrategyMixin):
    cron_expression: str | None = Field(default=None, description="Five-field cron expression")
    timezone: str | None = Field(default=None, description="Timezone for cron evaluation")
    title: str | None = Field(default=None, description="Schedule trigger title")
    mode: Literal["cron", "visual"] = Field(default="cron", description="Authoring surface")
    frequency: Literal["hourly", "daily", "weekly", "monthly"] | None = Field(
        default=None, description="Visual-mode frequency"
    )
    visual_config: VisualConfig | None = Field(default=None, description="Visual-mode settings")
    prompt: str | None = Field(default=None, description="Agent instruction text")


class WebhookCreatePayload(BaseModel):
    # user-authored trigger title (falls back to the generated webhook_id when empty)
    title: str | None = Field(default=None, description="Webhook trigger title")
    prompt: str = Field(..., description="Agent instruction text (required)")


class WebhookUpdatePayload(ConversationStrategyMixin):
    title: str | None = Field(default=None, description="Webhook trigger title")
    prompt: str | None = Field(default=None, description="Agent instruction text")


class PluginTriggerCreatePayload(BaseModel):
    # the tenant-owned subscription to bind this agent to (TriggerSubscription.id)
    subscription_id: str = Field(..., description="Subscription ID to bind")
    title: str | None = Field(default=None, description="Plugin trigger title")
    prompt: str = Field(..., description="Agent instruction template (required)")
    # optional single-event scope; None listens to every event of the subscription
    event_name: str | None = Field(default=None, description="Subscription event name to scope to")


class PluginTriggerUpdatePayload(ConversationStrategyMixin):
    title: str | None = Field(default=None, description="Plugin trigger title")
    prompt: str | None = Field(default=None, description="Agent instruction template")
    # partial update: None leaves the field unchanged, "" clears it back to "all events"
    event_name: str | None = Field(default=None, description="Subscription event name to scope to")


class AppTriggerResponse(ResponseModel):
    id: str
    trigger_type: str
    title: str
    provider_name: str | None = None
    status: AppTriggerStatus
    created_at: int | None = None
    updated_at: int | None = None
    # owning source row id (schedule plan / webhook / plugin trigger)
    source_id: str | None = None
    # webhook source
    webhook_url: str | None = None
    webhook_debug_url: str | None = None
    # schedule source
    cron_expression: str | None = None
    timezone: str | None = None
    mode: str | None = None
    frequency: str | None = None
    visual_config: dict[str, Any] | None = None
    next_run_at: int | None = None
    # trigger prompt (webhook + schedule)
    prompt: str | None = None
    # plugin binding single-event scope (None = all events)
    event_name: str | None = None
    # trigger-session-continuity P1
    conversation_key_mode: str | None = None
    conversation_key_extractor: dict[str, Any] | None = None
    continuity_window_seconds: int | None = None


register_schema_models(
    console_ns,
    TriggerEnablePayload,
    ScheduleCreatePayload,
    ScheduleUpdatePayload,
    WebhookCreatePayload,
    WebhookUpdatePayload,
    PluginTriggerCreatePayload,
    PluginTriggerUpdatePayload,
    AppTriggerResponse,
    ConversationStrategyMixin,
)


def _serialize_trigger(
    trigger: AppTrigger,
    *,
    webhook: WorkflowWebhookTrigger | None,
    schedule: WorkflowSchedulePlan | None,
) -> dict[str, Any]:
    """Build the wire representation for one AppTrigger, adding joined source fields."""
    payload: dict[str, Any] = {
        "id": trigger.id,
        "trigger_type": _WIRE_TRIGGER_TYPE.get(trigger.trigger_type, trigger.trigger_type),
        "title": trigger.title,
        "provider_name": trigger.provider_name,
        "status": trigger.status,
        "created_at": to_timestamp(trigger.created_at) if trigger.created_at else None,
        "updated_at": to_timestamp(trigger.updated_at) if trigger.updated_at else None,
        "source_id": trigger.source_id,
        # trigger-session-continuity P1: 会话策略(set=None 时前端走默认 1800s/none)
        "conversation_key_mode": trigger.conversation_key_mode,
        "conversation_key_extractor": trigger.conversation_key_extractor,
        "continuity_window_seconds": trigger.continuity_window_seconds,
    }

    if webhook is not None:
        payload["webhook_url"] = webhook.webhook_url or None
        payload["webhook_debug_url"] = webhook.webhook_debug_url or None
        payload["prompt"] = webhook.prompt

    if schedule is not None:
        payload["cron_expression"] = schedule.cron_expression
        payload["timezone"] = schedule.timezone
        payload["mode"] = schedule.mode
        payload["frequency"] = schedule.frequency
        payload["visual_config"] = schedule.visual_config
        payload["next_run_at"] = to_timestamp(schedule.next_run_at) if schedule.next_run_at else None
        payload["prompt"] = schedule.prompt

    if trigger.trigger_type == AppTriggerType.PLUGIN.value:
        # The plugin binding's prompt lives on the AppTrigger row itself (there is no
        # separate plugin source row to join); provider_name is already on the row.
        payload["prompt"] = trigger.prompt
        payload["event_name"] = trigger.event_name

    return payload


def _require_prompt(prompt: str) -> str:
    """Enforce the mandatory-prompt invariant at the create boundary.

    The prompt is the user-authored instruction fed to the Agent on trigger. Creation
    must not accept a blank instruction; whitespace-only input is rejected here rather
    than left to land in the source row as an empty string.
    """
    cleaned = prompt.strip()
    if not cleaned:
        raise BadRequest("prompt is required")
    return cleaned


def _resolve_cron_expression(
    mode: str,
    cron_expression: str | None,
    frequency: str | None,
    visual_config: VisualConfig | None,
) -> str:
    """Turn a payload's authoring input into a single authoritative cron expression.

    Cron mode trusts the raw expression. Visual mode delegates to
    ``ScheduleService.visual_to_cron`` so cron semantics (``L`` last-day, weekday
    mapping, 12h->24h) stay in the domain service rather than the adapter.
    """
    if mode == "visual":
        if not frequency or visual_config is None:
            raise BadRequest("visual mode requires frequency and visual_config")
        try:
            return ScheduleService.visual_to_cron(frequency, visual_config)
        except ScheduleConfigError as exc:
            # Resolution happens before the service's create/update try blocks in
            # both controllers, so translate domain validation errors here.
            raise BadRequest(str(exc)) from exc
    if not cron_expression:
        raise BadRequest("cron mode requires cron_expression")
    return cron_expression


def _load_webhooks(tenant_id: str, app_id: str) -> list[WorkflowWebhookTrigger]:
    return list(
        db.session.scalars(
            select(WorkflowWebhookTrigger).where(
                WorkflowWebhookTrigger.tenant_id == tenant_id,
                WorkflowWebhookTrigger.app_id == app_id,
            )
        ).all()
    )


def _load_schedule(tenant_id: str, app_id: str, schedule_id: str | None = None) -> WorkflowSchedulePlan | None:
    query = select(WorkflowSchedulePlan).where(
        WorkflowSchedulePlan.tenant_id == tenant_id,
        WorkflowSchedulePlan.app_id == app_id,
    )
    if schedule_id is not None:
        query = query.where(WorkflowSchedulePlan.id == schedule_id)
    return db.session.scalar(query.limit(1))


def _load_schedules(tenant_id: str, app_id: str) -> list[WorkflowSchedulePlan]:
    return list(
        db.session.scalars(
            select(WorkflowSchedulePlan).where(
                WorkflowSchedulePlan.tenant_id == tenant_id,
                WorkflowSchedulePlan.app_id == app_id,
            )
        ).all()
    )


@console_ns.route("/apps/<uuid:app_id>/triggers")
class AppTriggerListController(Resource):
    @console_ns.doc("list_app_triggers")
    @console_ns.doc(description="List all trigger sources for an application")
    @console_ns.doc(params={"app_id": "Application ID"})
    @console_ns.response(200, "Triggers retrieved successfully", console_ns.models[AppTriggerResponse.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_VIEW_LAYOUT)
    @with_current_tenant_id
    @get_app_model
    def get(self, current_tenant_id: str, app_model: App):
        triggers = AppTriggerService.list_triggers(current_tenant_id, app_model.id)
        webhooks = {w.id: w for w in _load_webhooks(current_tenant_id, app_model.id)}
        schedules = {s.id: s for s in _load_schedules(current_tenant_id, app_model.id)}
        data = [
            _serialize_trigger(
                trigger,
                webhook=webhooks.get(trigger.source_id),
                schedule=schedules.get(trigger.source_id),
            )
            for trigger in triggers
        ]
        return {"data": data}


@console_ns.route("/apps/<uuid:app_id>/trigger-enable")
class AppTriggerEnableController(Resource):
    @console_ns.doc("update_app_trigger_status")
    @console_ns.doc(description="Enable or disable a trigger source")
    @console_ns.doc(params={"app_id": "Application ID"})
    @console_ns.expect(console_ns.models[TriggerEnablePayload.__name__])
    @console_ns.response(200, "Trigger status updated", console_ns.models[AppTriggerResponse.__name__])
    @console_ns.response(404, "Trigger not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def post(self, current_tenant_id: str, app_model: App):
        payload = TriggerEnablePayload.model_validate(console_ns.payload or {})
        status = AppTriggerStatus.ENABLED if payload.enable_trigger else AppTriggerStatus.DISABLED
        trigger = AppTriggerService.update_status(current_tenant_id, payload.trigger_id, status)
        if trigger is None:
            raise NotFound("Trigger not found")
        # update_status commits inside its own session and detaches the row, leaving
        # every attribute expired; use the client-supplied id to re-fetch fresh.
        trigger = db.session.get(AppTrigger, payload.trigger_id)
        webhooks = {w.id: w for w in _load_webhooks(current_tenant_id, app_model.id)}
        schedule = _load_schedule(current_tenant_id, app_model.id, trigger.source_id) if trigger.source_id else None
        return _serialize_trigger(trigger, webhook=webhooks.get(trigger.source_id), schedule=schedule)


@console_ns.route("/apps/<uuid:app_id>/triggers/schedule")
class AppScheduleTriggerController(Resource):
    @console_ns.doc("create_schedule_trigger")
    @console_ns.doc(description="Create a schedule trigger for an application")
    @console_ns.doc(params={"app_id": "Application ID"})
    @console_ns.expect(console_ns.models[ScheduleCreatePayload.__name__])
    @console_ns.response(201, "Schedule trigger created", console_ns.models[AppTriggerResponse.__name__])
    @console_ns.response(400, "Invalid schedule configuration")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def post(self, current_tenant_id: str, app_model: App):
        payload = ScheduleCreatePayload.model_validate(console_ns.payload or {})
        cron_expression = _resolve_cron_expression(
            payload.mode,
            payload.cron_expression,
            payload.frequency,
            payload.visual_config,
        )
        config = ScheduleConfig(
            cron_expression=cron_expression,
            timezone=payload.timezone,
            mode=payload.mode,
            frequency=payload.frequency,
            visual_config=payload.visual_config.model_dump(exclude_none=True) if payload.visual_config else None,
            prompt=_require_prompt(payload.prompt),
        )
        try:
            schedule = ScheduleService.create_schedule(
                current_tenant_id,
                app_model.id,
                config,
                session=db.session,
            )
        except ScheduleConfigError as exc:
            raise BadRequest(str(exc)) from exc

        schedule_id = schedule.id
        db.session.flush()
        trigger = AppTriggerService.create_trigger(
            tenant_id=current_tenant_id,
            app_id=app_model.id,
            trigger_type=AppTriggerType.SCHEDULE,
            title=payload.title or config.cron_expression,
            source_id=schedule_id,
            status=AppTriggerStatus.ENABLED,
            session=db.session,
        )
        db.session.commit()
        return _serialize_trigger(trigger, webhook=None, schedule=schedule), 201


@console_ns.route("/apps/<uuid:app_id>/triggers/schedule/<uuid:schedule_id>")
class AppScheduleTriggerItemController(Resource):
    @console_ns.doc("update_schedule_trigger")
    @console_ns.doc(description="Update a schedule trigger for an application")
    @console_ns.doc(params={"app_id": "Application ID", "schedule_id": "Schedule plan ID"})
    @console_ns.expect(console_ns.models[ScheduleUpdatePayload.__name__])
    @console_ns.response(200, "Schedule trigger updated", console_ns.models[AppTriggerResponse.__name__])
    @console_ns.response(404, "Schedule not found")
    @console_ns.response(400, "Invalid schedule configuration")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def put(self, current_tenant_id: str, app_model: App, schedule_id: UUID):
        payload = ScheduleUpdatePayload.model_validate(console_ns.payload or {})
        # Mirror create: resolve authoring input to a single cron string, but keep
        # update's partial semantics — only overwrite a field when the payload names it.
        if payload.mode == "visual":
            cron_expression = _resolve_cron_expression(
                payload.mode,
                payload.cron_expression,
                payload.frequency,
                payload.visual_config,
            )
            timezone = payload.timezone
        else:
            cron_expression = payload.cron_expression
            timezone = payload.timezone
        updates = SchedulePlanUpdate(
            cron_expression=cron_expression,
            timezone=timezone,
            mode=payload.mode,
            frequency=payload.frequency,
            visual_config=payload.visual_config.model_dump(exclude_none=True) if payload.visual_config else None,
            prompt=payload.prompt,
        )
        try:
            schedule = ScheduleService.update_schedule(
                str(schedule_id),
                updates,
                session=db.session,
            )
        except ScheduleNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        except ScheduleConfigError as exc:
            raise BadRequest(str(exc)) from exc
        # A user-authored title overwrites the trigger-owner row title.
        trigger = _find_trigger_by_source(current_tenant_id, app_model.id, str(schedule_id))
        if trigger is None:
            raise NotFound("Trigger not found")
        if payload.title is not None:
            trigger.title = payload.title
        _apply_conversation_strategy(trigger, payload)
        db.session.commit()
        return _serialize_trigger(trigger, webhook=None, schedule=schedule)

    @console_ns.doc("delete_schedule_trigger")
    @console_ns.doc(description="Delete a schedule trigger for an application")
    @console_ns.doc(params={"app_id": "Application ID", "schedule_id": "Schedule plan ID"})
    @console_ns.response(204, "Schedule trigger deleted")
    @console_ns.response(404, "Schedule not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def delete(self, current_tenant_id: str, app_model: App, schedule_id: UUID):
        try:
            ScheduleService.delete_schedule(str(schedule_id), session=db.session)
        except ScheduleNotFoundError as exc:
            raise NotFound(str(exc)) from exc
        trigger = _find_trigger_by_source(current_tenant_id, app_model.id, str(schedule_id))
        if trigger is not None:
            db.session.delete(trigger)
        db.session.commit()
        return "", 204


@console_ns.route("/apps/<uuid:app_id>/triggers/webhook")
class AppWebhookTriggerController(Resource):
    @console_ns.doc("create_webhook_trigger")
    @console_ns.doc(description="Generate a webhook URL for an application")
    @console_ns.doc(params={"app_id": "Application ID"})
    @console_ns.response(201, "Webhook trigger created", console_ns.models[AppTriggerResponse.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_user_id
    @with_current_tenant_id
    @get_app_model
    def post(self, current_tenant_id: str, current_user_id: str, app_model: App):
        payload = WebhookCreatePayload.model_validate(console_ns.payload or {})
        webhook = WebhookService.create_webhook_trigger(
            app_id=app_model.id,
            tenant_id=current_tenant_id,
            created_by=current_user_id,
            prompt=_require_prompt(payload.prompt),
            title=payload.title or "",
            session=db.session,
        )
        db.session.commit()
        trigger = _find_trigger_by_source(current_tenant_id, app_model.id, webhook.id)
        if trigger is None:
            raise NotFound("Trigger not found")
        return _serialize_trigger(trigger, webhook=webhook, schedule=None), 201


@console_ns.route("/apps/<uuid:app_id>/triggers/webhook/<uuid:webhook_id>")
class AppWebhookTriggerItemController(Resource):
    @console_ns.doc("update_webhook_trigger")
    @console_ns.doc(description="Update a webhook trigger's prompt and title")
    @console_ns.doc(params={"app_id": "Application ID", "webhook_id": "Webhook trigger ID"})
    @console_ns.expect(console_ns.models[WebhookUpdatePayload.__name__])
    @console_ns.response(200, "Webhook trigger updated", console_ns.models[AppTriggerResponse.__name__])
    @console_ns.response(404, "Webhook trigger not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def put(self, current_tenant_id: str, app_model: App, webhook_id: UUID):
        payload = WebhookUpdatePayload.model_validate(console_ns.payload or {})
        prompt = _require_prompt(payload.prompt) if payload.prompt is not None else None
        try:
            webhook = WebhookService.update_webhook_trigger(
                webhook_id=str(webhook_id),
                app_id=app_model.id,
                tenant_id=current_tenant_id,
                prompt=prompt,
                title=payload.title,
                session=db.session,
            )
        except ValueError as exc:
            raise NotFound(str(exc)) from exc
        db.session.commit()
        trigger = _find_trigger_by_source(current_tenant_id, app_model.id, str(webhook_id))
        if trigger is None:
            raise NotFound("Trigger not found")
        _apply_conversation_strategy(trigger, payload)
        db.session.commit()
        return _serialize_trigger(trigger, webhook=webhook, schedule=None)

    @console_ns.doc("delete_webhook_trigger")
    @console_ns.doc(description="Delete a webhook trigger for an application")
    @console_ns.doc(params={"app_id": "Application ID", "webhook_id": "Webhook trigger ID"})
    @console_ns.response(204, "Webhook trigger deleted")
    @console_ns.response(404, "Webhook not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def delete(self, current_tenant_id: str, app_model: App, webhook_id: UUID):
        deleted = WebhookService.delete_webhook_trigger(
            webhook_id=str(webhook_id),
            app_id=app_model.id,
            tenant_id=current_tenant_id,
            session=db.session,
        )
        if not deleted:
            raise NotFound("Webhook not found")
        db.session.commit()
        return "", 204


def _apply_conversation_strategy(trigger: AppTrigger, payload: ConversationStrategyMixin) -> None:
    """trigger-session-continuity P1: 把 update payload 中的会话策略字段写入 AppTrigger。

    PATCH 语义按 ``model_fields_set`` 区分:
    - 字段**缺席** → 不改变(老客户端/局部更新不受影响);
    - 字段**显式 null** → 清空/归位默认(前端 ``conversationStrategyToPatch``
      固定全量发送三个字段,用 null 表达"清掉"),对应列的 NULL = 默认
      (mode "none" / 窗口 1800s / 无 extractor)。
    """
    fields_set = payload.model_fields_set
    if "conversation_key_mode" in fields_set:
        mode = payload.conversation_key_mode
        trigger.conversation_key_mode = None if mode in (None, "none") else mode
    if "conversation_key_extractor" in fields_set:
        trigger.conversation_key_extractor = payload.conversation_key_extractor
    if "continuity_window_seconds" in fields_set:
        window = payload.continuity_window_seconds
        trigger.continuity_window_seconds = window if window and window > 0 else None


def _find_trigger_by_source(tenant_id: str, app_id: str, source_id: str) -> AppTrigger | None:
    return db.session.scalar(
        select(AppTrigger)
        .where(
            AppTrigger.tenant_id == tenant_id,
            AppTrigger.app_id == app_id,
            AppTrigger.source_id == source_id,
        )
        .limit(1)
    )


@console_ns.route("/apps/<uuid:app_id>/triggers/plugin")
class AppPluginTriggerController(Resource):
    @console_ns.doc("bind_plugin_trigger")
    @console_ns.doc(description="Bind an existing plugin subscription to the application as a trigger")
    @console_ns.doc(params={"app_id": "Application ID"})
    @console_ns.expect(console_ns.models[PluginTriggerCreatePayload.__name__])
    @console_ns.response(201, "Plugin trigger bound", console_ns.models[AppTriggerResponse.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def post(self, current_tenant_id: str, app_model: App):
        payload = PluginTriggerCreatePayload.model_validate(console_ns.payload or {})
        try:
            trigger = PluginTriggerService.bind_subscription(
                tenant_id=current_tenant_id,
                app_id=app_model.id,
                subscription_id=payload.subscription_id,
                prompt=_require_prompt(payload.prompt),
                title=payload.title or "",
                event_name=payload.event_name,
                session=db.session,
            )
        except ValueError as exc:
            raise NotFound(str(exc)) from exc
        db.session.commit()
        return _serialize_trigger(trigger, webhook=None, schedule=None), 201


@console_ns.route("/apps/<uuid:app_id>/triggers/plugin/<uuid:trigger_id>")
class AppPluginTriggerItemController(Resource):
    @console_ns.doc("update_plugin_trigger_binding")
    @console_ns.doc(description="Update a plugin trigger binding's prompt and title")
    @console_ns.doc(params={"app_id": "Application ID", "trigger_id": "Plugin binding ID"})
    @console_ns.expect(console_ns.models[PluginTriggerUpdatePayload.__name__])
    @console_ns.response(200, "Plugin binding updated", console_ns.models[AppTriggerResponse.__name__])
    @console_ns.response(404, "Plugin binding not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def put(self, current_tenant_id: str, app_model: App, trigger_id: UUID):
        payload = PluginTriggerUpdatePayload.model_validate(console_ns.payload or {})
        prompt = _require_prompt(payload.prompt) if payload.prompt is not None else None
        try:
            trigger = PluginTriggerService.update_binding(
                tenant_id=current_tenant_id,
                app_id=app_model.id,
                trigger_id=str(trigger_id),
                prompt=prompt,
                title=payload.title,
                event_name=payload.event_name,
                session=db.session,
            )
        except ValueError as exc:
            raise NotFound(str(exc)) from exc
        db.session.commit()
        # trigger may be detached after service commit; reload and apply strategy patch.
        trigger = db.session.get(AppTrigger, str(trigger_id)) or trigger
        _apply_conversation_strategy(trigger, payload)
        db.session.commit()
        return _serialize_trigger(trigger, webhook=None, schedule=None)

    @console_ns.doc("unbind_plugin_trigger")
    @console_ns.doc(description="Unbind a plugin trigger (delete the AppTrigger row, keep the subscription)")
    @console_ns.doc(params={"app_id": "Application ID", "trigger_id": "Plugin binding ID"})
    @console_ns.response(204, "Plugin binding removed")
    @console_ns.response(404, "Plugin binding not found")
    @login_required
    @account_initialization_required
    @setup_required
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @with_current_tenant_id
    @get_app_model
    def delete(self, current_tenant_id: str, app_model: App, trigger_id: UUID):
        removed = PluginTriggerService.unbind_subscription(
            tenant_id=current_tenant_id,
            app_id=app_model.id,
            trigger_id=str(trigger_id),
            session=db.session,
        )
        if not removed:
            raise NotFound("Plugin binding not found")
        db.session.commit()
        return "", 204

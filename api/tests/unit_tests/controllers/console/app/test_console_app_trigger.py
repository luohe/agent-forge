from __future__ import annotations

import datetime
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

import pytest
from flask import Flask
from werkzeug.exceptions import BadRequest, NotFound

from controllers.console import console_ns
from controllers.console.app.trigger import (
    AppScheduleTriggerController,
    AppScheduleTriggerItemController,
    AppTriggerEnableController,
    AppTriggerListController,
    AppWebhookTriggerController,
    AppWebhookTriggerItemController,
    WebhookUpdatePayload,
    _apply_conversation_strategy,
    _serialize_trigger,
)
from core.workflow.nodes.trigger_schedule.exc import (
    ScheduleConfigError,
    ScheduleNotFoundError,
)
from models.enums import AppTriggerStatus, AppTriggerType
from models.trigger import AppTrigger

_GMT = "controllers.console.app.trigger"
_UTC = datetime.datetime(2026, 1, 1, 0, 0, tzinfo=datetime.UTC)


def _trigger_row(**overrides) -> SimpleNamespace:
    fields = {
        "id": "trigger-1",
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "trigger_type": AppTriggerType.WEBHOOK.value,
        "title": "webhook-1",
        "source_id": "webhook-1",
        "provider_name": "acme",
        "status": AppTriggerStatus.ENABLED,
        "created_at": _UTC,
        "updated_at": _UTC,
        # trigger-session-continuity P1 三列
        "conversation_key_mode": None,
        "conversation_key_extractor": None,
        "continuity_window_seconds": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _webhook_row(**overrides) -> SimpleNamespace:
    fields = {
        "id": "webhook-1",
        "webhook_url": "https://example.com/wh/1",
        "webhook_debug_url": "https://example.com/wh/1/debug",
        "prompt": "处理本次触发内容",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _schedule_row(**overrides) -> SimpleNamespace:
    fields = {
        "id": "schedule-1",
        "cron_expression": "0 12 * * *",
        "timezone": "Asia/Shanghai",
        "next_run_at": _UTC,
        "prompt": "处理本次触发内容",
        "mode": "cron",
        "frequency": None,
        "visual_config": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


class TestSerializeTrigger:
    def test_wire_prefix_and_webhook_fields(self):
        payload = _serialize_trigger(
            _trigger_row(),
            webhook=_webhook_row(),
            schedule=None,
        )
        assert payload["trigger_type"] == "trigger-webhook"
        assert payload["webhook_url"] == "https://example.com/wh/1"
        assert payload["webhook_debug_url"] == "https://example.com/wh/1/debug"
        assert payload["source_id"] == "webhook-1"
        assert "cron_expression" not in payload

    def test_schedule_fields_and_next_run_at(self):
        payload = _serialize_trigger(
            _trigger_row(trigger_type=AppTriggerType.SCHEDULE.value, source_id="schedule-1"),
            webhook=None,
            schedule=_schedule_row(),
        )
        assert payload["trigger_type"] == "trigger-schedule"
        assert payload["cron_expression"] == "0 12 * * *"
        assert payload["timezone"] == "Asia/Shanghai"
        assert payload["next_run_at"] == int(_UTC.timestamp())
        assert payload["source_id"] == "schedule-1"
        assert "webhook_url" not in payload

    def test_unknown_type_passthrough_and_null_timestamps(self):
        payload = _serialize_trigger(
            _trigger_row(
                trigger_type="unknown-type",
                created_at=None,
                updated_at=None,
            ),
            webhook=None,
            schedule=None,
        )
        assert payload["trigger_type"] == "unknown-type"
        assert payload["created_at"] is None
        assert payload["updated_at"] is None


class TestListController:
    def test_joins_webhook_and_schedule_by_source_id(self):
        api = AppTriggerListController()
        method = unwrap(api.get)
        webhook_trigger = _trigger_row(id="t-webhook", source_id="webhook-1")
        schedule_trigger = _trigger_row(
            id="t-schedule",
            trigger_type=AppTriggerType.SCHEDULE.value if False else AppTriggerType.SCHEDULE.value,
            source_id="schedule-1",
        )

        with (
            patch(
                f"{_GMT}.AppTriggerService.list_triggers",
                return_value=[webhook_trigger, schedule_trigger],
            ) as list_triggers,
            patch(f"{_GMT}._load_webhooks", return_value=[_webhook_row()]) as load_webhooks,
            patch(f"{_GMT}._load_schedules", return_value=[_schedule_row()]) as load_schedules,
        ):
            result = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
            )

        assert result["data"][0]["webhook_url"] == "https://example.com/wh/1"
        assert result["data"][1]["cron_expression"] == "0 12 * * *"
        assert result["data"][0]["trigger_type"] == "trigger-webhook"
        assert result["data"][1]["trigger_type"] == "trigger-schedule"
        list_triggers.assert_called_once_with("tenant-1", "app-1")
        load_webhooks.assert_called_once_with("tenant-1", "app-1")
        load_schedules.assert_called_once_with("tenant-1", "app-1")

    def test_joins_multiple_webhooks_by_source_id(self):
        api = AppTriggerListController()
        method = unwrap(api.get)
        webhook_a = _trigger_row(id="t-a", source_id="webhook-a")
        webhook_b = _trigger_row(id="t-b", source_id="webhook-b")

        with (
            patch(
                f"{_GMT}.AppTriggerService.list_triggers",
                return_value=[webhook_a, webhook_b],
            ),
            patch(
                f"{_GMT}._load_webhooks",
                return_value=[
                    _webhook_row(id="webhook-a", webhook_url="https://example.com/wh/a"),
                    _webhook_row(id="webhook-b", webhook_url="https://example.com/wh/b"),
                ],
            ),
            patch(f"{_GMT}._load_schedules", return_value=[]),
        ):
            result = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
            )

        assert result["data"][0]["webhook_url"] == "https://example.com/wh/a"
        assert result["data"][1]["webhook_url"] == "https://example.com/wh/b"


class TestEnableController:
    def test_enable_returns_serialized_trigger(self):
        api = AppTriggerEnableController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"trigger_id": "trigger-1", "enable_trigger": True}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(
                f"{_GMT}.AppTriggerService.update_status",
                return_value=_trigger_row(),
            ) as update_status,
            patch(f"{_GMT}.db.session.get", return_value=_trigger_row(source_id="webhook-1")) as session_get,
            patch(f"{_GMT}._load_webhooks", return_value=[_webhook_row()]) as load_webhooks,
            patch(f"{_GMT}._load_schedule", return_value=None),
        ):
            result = method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

        update_status.assert_called_once_with("tenant-1", "trigger-1", AppTriggerStatus.ENABLED)
        session_get.assert_called_once_with(AppTrigger, "trigger-1")
        load_webhooks.assert_called_once_with("tenant-1", "app-1")
        assert result["trigger_type"] == "trigger-webhook"
        assert result["source_id"] == "webhook-1"
        assert result["webhook_url"] == "https://example.com/wh/1"

    def test_enable_raises_not_found_when_missing(self):
        api = AppTriggerEnableController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"trigger_id": "missing", "enable_trigger": False}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.AppTriggerService.update_status", return_value=None),
        ):
            with pytest.raises(NotFound):
                method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))


class TestScheduleCreateController:
    def test_create_schedule_writes_trigger_and_commits(self):
        api = AppScheduleTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"cron_expression": "0 12 * * *", "timezone": "Asia/Shanghai", "prompt": "处理本次触发内容"}
        schedule = _schedule_row()

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.create_schedule", return_value=schedule) as create_schedule,
            patch(f"{_GMT}.db.session.flush") as flush,
            patch(f"{_GMT}.AppTriggerService.create_trigger", return_value=_trigger_row()) as create_trigger,
            patch(f"{_GMT}.db.session.commit") as commit,
        ):
            result, status = method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

        assert status == 201
        assert result["cron_expression"] == "0 12 * * *"
        create_trigger.assert_called_once()
        create_trigger_kwargs = create_trigger.call_args.kwargs
        assert create_trigger_kwargs["trigger_type"] == AppTriggerType.SCHEDULE
        assert create_trigger_kwargs["source_id"] == "schedule-1"
        assert create_trigger_kwargs["status"] == AppTriggerStatus.ENABLED
        assert create_schedule.call_args.args[2].prompt == "处理本次触发内容"
        flush.assert_called_once()
        commit.assert_called_once()

    def test_create_visual_schedule_omits_unset_fields(self):
        api = AppScheduleTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {
            "mode": "visual",
            "frequency": "hourly",
            "visual_config": {"on_minute": 0},
            "timezone": "Asia/Shanghai",
            "prompt": "处理本次触发内容",
        }

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.create_schedule", return_value=_schedule_row()) as create_schedule,
            patch(f"{_GMT}.db.session.flush"),
            patch(f"{_GMT}.AppTriggerService.create_trigger", return_value=_trigger_row()),
            patch(f"{_GMT}.db.session.commit"),
        ):
            _, status = method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

        assert status == 201
        assert create_schedule.call_args.args[2].visual_config == {"on_minute": 0}

    def test_create_schedule_bad_config_raises_400(self):
        api = AppScheduleTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"cron_expression": "bad", "timezone": "UTC", "prompt": "处理本次触发内容"}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(
                f"{_GMT}.ScheduleService.create_schedule",
                side_effect=ScheduleConfigError(),
            ),
        ):
            with pytest.raises(BadRequest):
                method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

    @pytest.mark.parametrize(
        ("frequency", "visual_config"),
        [
            ("daily", {"time": None}),
            ("weekly", {"time": None, "weekdays": ["mon"]}),
            ("monthly", {"time": None, "monthly_days": [1]}),
        ],
    )
    def test_create_visual_schedule_without_time_raises_400(self, frequency, visual_config):
        api = AppScheduleTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {
            "mode": "visual",
            "frequency": frequency,
            "visual_config": visual_config,
            "timezone": "Asia/Shanghai",
            "prompt": "处理本次触发内容",
        }

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.create_schedule") as create_schedule,
        ):
            with pytest.raises(BadRequest, match="time is required"):
                method(api, "tenant-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

        create_schedule.assert_not_called()


class TestScheduleItemController:
    def test_update_schedule_returns_trigger(self):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.put)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"cron_expression": "1 2 * * *"}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.update_schedule", return_value=_schedule_row()),
            patch(f"{_GMT}.db.session.commit"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=_trigger_row()),
        ):
            result = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                schedule_id="schedule-1",
            )

        assert result["trigger_type"] == "trigger-webhook"

    def test_update_visual_schedule_omits_unset_fields(self):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.put)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {
            "mode": "visual",
            "frequency": "weekly",
            "visual_config": {"time": "10:00 AM", "weekdays": ["mon"]},
            "timezone": "Asia/Shanghai",
        }

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.update_schedule", return_value=_schedule_row()) as update_schedule,
            patch(f"{_GMT}.db.session.commit"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=_trigger_row()),
        ):
            method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                schedule_id="schedule-1",
            )

        assert update_schedule.call_args.args[1].visual_config == {"time": "10:00 AM", "weekdays": ["mon"]}

    @pytest.mark.parametrize(
        ("frequency", "visual_config"),
        [
            ("daily", {"time": None}),
            ("weekly", {"time": None, "weekdays": ["mon"]}),
            ("monthly", {"time": None, "monthly_days": [1]}),
        ],
    )
    def test_update_visual_schedule_without_time_raises_400(self, frequency, visual_config):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.put)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {
            "mode": "visual",
            "frequency": frequency,
            "visual_config": visual_config,
            "timezone": "Asia/Shanghai",
            "prompt": "处理本次触发内容",
        }

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.update_schedule") as update_schedule,
        ):
            with pytest.raises(BadRequest, match="time is required"):
                method(
                    api,
                    "tenant-1",
                    app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                    schedule_id="schedule-1",
                )

        update_schedule.assert_not_called()

    def test_update_missing_schedule_raises_not_found(self):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.put)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"cron_expression": "1 2 * * *"}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.ScheduleService.update_schedule", side_effect=ScheduleNotFoundError()),
        ):
            with pytest.raises(NotFound):
                method(
                    api,
                    "tenant-1",
                    app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                    schedule_id="schedule-1",
                )

    def test_delete_schedule_removes_trigger(self):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.delete)

        with (
            patch(f"{_GMT}.ScheduleService.delete_schedule"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=_trigger_row()),
            patch(f"{_GMT}.db.session.delete") as delete,
            patch(f"{_GMT}.db.session.commit") as commit,
        ):
            result, status = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                schedule_id="schedule-1",
            )

        assert status == 204
        delete.assert_called_once()
        commit.assert_called_once()

    def test_delete_schedule_skips_missing_trigger(self):
        api = AppScheduleTriggerItemController()
        method = unwrap(api.delete)

        with (
            patch(f"{_GMT}.ScheduleService.delete_schedule"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=None),
            patch(f"{_GMT}.db.session.delete") as delete,
            patch(f"{_GMT}.db.session.commit") as commit,
        ):
            result, status = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                schedule_id="schedule-1",
            )

        assert status == 204
        delete.assert_not_called()
        commit.assert_called_once()


class TestWebhookController:
    def test_create_webhook_returns_serialized_trigger(self):
        api = AppWebhookTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"title": "订单创建", "prompt": "处理本次触发内容"}
        webhook = _webhook_row()

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.WebhookService.create_webhook_trigger", return_value=webhook) as create,
            patch(f"{_GMT}.db.session.commit"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=_trigger_row()),
        ):
            result, status = method(
                api,
                "tenant-1",
                "user-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
            )

        assert status == 201
        create.assert_called_once()
        assert create.call_args.kwargs["app_id"] == "app-1"
        assert create.call_args.kwargs["tenant_id"] == "tenant-1"
        assert create.call_args.kwargs["created_by"] == "user-1"
        assert create.call_args.kwargs["prompt"] == "处理本次触发内容"
        assert create.call_args.kwargs["title"] == "订单创建"
        assert result["webhook_url"] == "https://example.com/wh/1"

    def test_create_webhook_blank_prompt_raises_bad_request(self):
        api = AppWebhookTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"prompt": "   "}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
        ):
            with pytest.raises(BadRequest):
                method(api, "tenant-1", "user-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))

    def test_create_webhook_not_found_raises(self):
        api = AppWebhookTriggerController()
        method = unwrap(api.post)
        app = Flask(__name__)
        app.config["TESTING"] = True
        payload = {"prompt": "处理本次触发内容"}

        with (
            app.test_request_context("/", json=payload),
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value=payload),
            patch(f"{_GMT}.WebhookService.create_webhook_trigger", return_value=_webhook_row()),
            patch(f"{_GMT}.db.session.commit"),
            patch(f"{_GMT}._find_trigger_by_source", return_value=None),
        ):
            with pytest.raises(NotFound):
                method(api, "tenant-1", "user-1", app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"))


class TestApplyConversationStrategy:
    """PATCH null 语义:字段缺席 = 不改变;显式 null = 清空/归位默认。

    前端 conversationStrategyToPatch 固定全量发送三个字段,用 null 表达"清掉";
    若把 None 一律当"不改变",窗口期/抽取器会永远改不回默认(脏数据残留)。
    """

    _EXTRACTOR = {"sources": [{"type": "body", "path": "user.id"}], "fallback": "trigger"}

    def _stale_trigger(self) -> SimpleNamespace:
        return _trigger_row(
            conversation_key_mode="extract",
            conversation_key_extractor=self._EXTRACTOR,
            continuity_window_seconds=3600,
        )

    def test_absent_fields_leave_columns_unchanged(self):
        trigger = self._stale_trigger()
        _apply_conversation_strategy(trigger, WebhookUpdatePayload())
        assert trigger.conversation_key_mode == "extract"
        assert trigger.conversation_key_extractor == self._EXTRACTOR
        assert trigger.continuity_window_seconds == 3600

    def test_explicit_null_resets_columns_to_defaults(self):
        trigger = self._stale_trigger()
        _apply_conversation_strategy(
            trigger,
            WebhookUpdatePayload(
                conversation_key_mode=None,
                conversation_key_extractor=None,
                continuity_window_seconds=None,
            ),
        )
        assert trigger.conversation_key_mode is None
        assert trigger.conversation_key_extractor is None
        assert trigger.continuity_window_seconds is None

    def test_mode_none_string_and_non_positive_window_normalize_to_null(self):
        trigger = self._stale_trigger()
        _apply_conversation_strategy(
            trigger,
            WebhookUpdatePayload(conversation_key_mode="none", continuity_window_seconds=0),
        )
        assert trigger.conversation_key_mode is None
        assert trigger.continuity_window_seconds is None
        # 未显式提供的 extractor 不改变
        assert trigger.conversation_key_extractor == self._EXTRACTOR

    def test_explicit_values_are_written(self):
        trigger = _trigger_row()
        extractor = {"sources": [{"type": "query", "name": "tid"}], "fallback": "new_session"}
        _apply_conversation_strategy(
            trigger,
            WebhookUpdatePayload(
                conversation_key_mode="extract",
                conversation_key_extractor=extractor,
                continuity_window_seconds=900,
            ),
        )
        assert trigger.conversation_key_mode == "extract"
        assert trigger.conversation_key_extractor == extractor
        assert trigger.continuity_window_seconds == 900


class TestWebhookItemController:
    def test_delete_webhook_removes_trigger(self):
        api = AppWebhookTriggerItemController()
        method = unwrap(api.delete)

        with (
            patch.object(type(console_ns), "payload", new_callable=PropertyMock, return_value={}),
            patch(f"{_GMT}.WebhookService.delete_webhook_trigger", return_value=True) as delete_webhook,
            patch(f"{_GMT}.db.session") as session,
            patch(f"{_GMT}.db.session.commit") as commit,
        ):
            result, status = method(
                api,
                "tenant-1",
                app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                webhook_id="webhook-1",
            )

        assert status == 204
        delete_webhook.assert_called_once_with(
            webhook_id="webhook-1",
            app_id="app-1",
            tenant_id="tenant-1",
            session=session,
        )
        commit.assert_called_once()

    def test_delete_webhook_missing_raises_not_found(self):
        api = AppWebhookTriggerItemController()
        method = unwrap(api.delete)

        with (
            patch(f"{_GMT}.WebhookService.delete_webhook_trigger", return_value=False) as delete_webhook,
            patch(f"{_GMT}.db.session.commit") as commit,
        ):
            with pytest.raises(NotFound):
                method(
                    api,
                    "tenant-1",
                    app_model=SimpleNamespace(id="app-1", tenant_id="tenant-1"),
                    webhook_id="webhook-1",
                )

        commit.assert_not_called()

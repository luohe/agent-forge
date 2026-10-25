from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from models.enums import AppTriggerStatus, AppTriggerType
from services.trigger.plugin_trigger_service import PluginTriggerService

_SVC_PATH = "services.trigger.plugin_trigger_service"


def _subscription(**overrides) -> SimpleNamespace:
    fields = {
        "id": "sub-1",
        "name": "github",
        "tenant_id": "tenant-1",
        "provider_id": "langgenius/github/github",
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _binding(**overrides) -> SimpleNamespace:
    fields = {
        "id": "trigger-1",
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "trigger_type": AppTriggerType.PLUGIN.value,
        "title": "github",
        "source_id": "sub-1",
        "provider_name": "langgenius/github/github",
        "prompt": "{{event.body}}",
        "status": AppTriggerStatus.ENABLED.value,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


class TestBindSubscription:
    def test_binds_subscription_as_plugin_trigger(self):
        session = MagicMock()
        subscription = _subscription()
        session.scalar.return_value = subscription

        with patch(f"{_SVC_PATH}.AppTriggerService.create_trigger") as create_trigger:
            created = _binding()
            create_trigger.return_value = created
            result = PluginTriggerService.bind_subscription(
                tenant_id="tenant-1",
                app_id="app-1",
                subscription_id="sub-1",
                prompt="  {{event.body}}  ",
                title="",
                session=session,
            )

        assert result is created
        # ownership rebuilt: tenant + subscription id scope the lookup
        stmt = session.scalar.call_args.args[0]
        assert "trigger_subscriptions.tenant_id" in str(stmt.compile())
        assert "trigger_subscriptions.id" in str(stmt.compile())

        create_trigger.assert_called_once()
        kwargs = create_trigger.call_args.kwargs
        assert kwargs["trigger_type"] == AppTriggerType.PLUGIN
        assert kwargs["source_id"] == "sub-1"
        assert kwargs["provider_name"] == "langgenius/github/github"
        assert kwargs["title"] == "github"  # falls back to subscription name
        assert created.prompt == "{{event.body}}"  # stripped
        session.flush.assert_called()

    def test_bind_uses_title_when_provided(self):
        session = MagicMock()
        session.scalar.return_value = _subscription()

        with patch(f"{_SVC_PATH}.AppTriggerService.create_trigger") as create_trigger:
            create_trigger.return_value = _binding()
            PluginTriggerService.bind_subscription(
                tenant_id="tenant-1",
                app_id="app-1",
                subscription_id="sub-1",
                prompt="hi",
                title="  My Event  ",
                session=session,
            )

        assert create_trigger.call_args.kwargs["title"] == "My Event"

    def test_bind_sets_event_name(self):
        session = MagicMock()
        session.scalar.return_value = _subscription()

        with patch(f"{_SVC_PATH}.AppTriggerService.create_trigger") as create_trigger:
            created = _binding()
            create_trigger.return_value = created
            PluginTriggerService.bind_subscription(
                tenant_id="tenant-1",
                app_id="app-1",
                subscription_id="sub-1",
                prompt="hi",
                event_name="  issue.opened  ",
                session=session,
            )

        assert created.event_name == "issue.opened"  # stripped

    def test_bind_none_event_name_listens_to_all_events(self):
        session = MagicMock()
        session.scalar.return_value = _subscription()

        with patch(f"{_SVC_PATH}.AppTriggerService.create_trigger") as create_trigger:
            created = _binding()
            create_trigger.return_value = created
            PluginTriggerService.bind_subscription(
                tenant_id="tenant-1",
                app_id="app-1",
                subscription_id="sub-1",
                prompt="hi",
                event_name=None,
                session=session,
            )

        assert created.event_name is None

    def test_bind_raises_when_subscription_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        with pytest.raises(ValueError):
            PluginTriggerService.bind_subscription(
                tenant_id="tenant-1",
                app_id="app-1",
                subscription_id="missing",
                prompt="hi",
                session=session,
            )


class TestUpdateBinding:
    def test_updates_prompt_and_title_scoped_to_tenant_app(self):
        session = MagicMock()
        trigger = _binding()
        session.scalar.return_value = trigger

        result = PluginTriggerService.update_binding(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="trigger-1",
            prompt="  new prompt  ",
            title="  New Title  ",
            session=session,
        )

        assert result is trigger
        assert trigger.prompt == "new prompt"
        assert trigger.title == "New Title"
        stmt = session.scalar.call_args.args[0]
        compiled = str(stmt.compile())
        assert "app_triggers.tenant_id" in compiled
        assert "app_triggers.app_id" in compiled
        assert "app_triggers.id" in compiled
        assert AppTriggerType.PLUGIN.value in stmt.compile().params.values()

    def test_update_none_leaves_fields_unchanged(self):
        session = MagicMock()
        trigger = _binding()
        session.scalar.return_value = trigger

        PluginTriggerService.update_binding(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="trigger-1",
            prompt=None,
            title=None,
            session=session,
        )

        assert trigger.prompt == "{{event.body}}"
        assert trigger.title == "github"

    def test_update_event_name_set_and_clear(self):
        session = MagicMock()
        trigger = _binding()
        session.scalar.return_value = trigger

        PluginTriggerService.update_binding(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="trigger-1",
            prompt=None,
            title=None,
            event_name="issue.opened",
            session=session,
        )
        assert trigger.event_name == "issue.opened"

        # empty event name clears back to "listen to all events"
        PluginTriggerService.update_binding(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="trigger-1",
            prompt=None,
            title=None,
            event_name="",
            session=session,
        )
        assert trigger.event_name is None

    def test_update_raises_when_binding_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        with pytest.raises(ValueError):
            PluginTriggerService.update_binding(
                tenant_id="tenant-1",
                app_id="app-1",
                trigger_id="missing",
                prompt="hi",
                title=None,
                session=session,
            )


class TestUnbindSubscription:
    def test_unbind_deletes_row(self):
        session = MagicMock()
        session.scalar.return_value = _binding()

        removed = PluginTriggerService.unbind_subscription(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="trigger-1",
            session=session,
        )

        assert removed is True
        session.delete.assert_called_once()
        session.flush.assert_called_once()

    def test_unbind_returns_false_when_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        removed = PluginTriggerService.unbind_subscription(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_id="missing",
            session=session,
        )

        assert removed is False
        session.delete.assert_not_called()

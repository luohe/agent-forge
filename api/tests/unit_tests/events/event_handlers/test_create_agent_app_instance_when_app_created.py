import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from events.event_handlers import create_agent_app_instance_when_app_created as handler_module
from models.model import AppMode


def test_handle_queues_provisioning_for_agent_app(monkeypatch: pytest.MonkeyPatch) -> None:
    delay = MagicMock()
    monkeypatch.setattr(handler_module.create_agent_app_instance_task, "delay", delay)

    handler_module.handle(SimpleNamespace(id="app-1", mode=AppMode.AGENT))

    # App creation only provisions the preview surface; the role is explicit so a
    # dropped default can never route a published provision here.
    delay.assert_called_once_with("app-1", "preview")


def test_handle_skips_non_agent_app(monkeypatch: pytest.MonkeyPatch) -> None:
    delay = MagicMock()
    monkeypatch.setattr(handler_module.create_agent_app_instance_task, "delay", delay)

    handler_module.handle(SimpleNamespace(id="app-2", mode=AppMode.CHAT))

    delay.assert_not_called()


def test_handle_does_not_fail_app_creation_when_queue_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(
        handler_module.create_agent_app_instance_task,
        "delay",
        MagicMock(side_effect=ConnectionError("broker unavailable")),
    )

    with caplog.at_level(logging.ERROR, logger=handler_module.logger.name):
        handler_module.handle(SimpleNamespace(id="app-3", mode=AppMode.AGENT))

    assert "Failed to queue agent app instance provisioning for app app-3" in caplog.text

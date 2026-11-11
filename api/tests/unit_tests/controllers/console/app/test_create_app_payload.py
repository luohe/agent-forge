"""Regression tests for CreateAppPayload mode validation."""

import pytest
from pydantic import ValidationError

from controllers.console.app.app import ALLOW_CREATE_APP_MODES, CreateAppPayload


class TestCreateAppPayloadMode:
    @pytest.mark.parametrize(
        "mode",
        ["chat", "agent-chat", "advanced-chat", "workflow", "completion", "agent"],
    )
    def test_accepts_supported_modes(self, mode: str):
        payload = CreateAppPayload.model_validate({"name": "X", "mode": mode})
        assert payload.mode == mode

    def test_allows_agent_mode_for_console_creation(self):
        payload = CreateAppPayload.model_validate(
            {
                "name": "Research Agent",
                "description": "Find things",
                "mode": "agent",
                "icon_type": "emoji",
                "icon": "🤖",
                "icon_background": "#FFEAD5",
            }
        )

        assert payload.mode == "agent"
        assert "agent" in ALLOW_CREATE_APP_MODES

    def test_rejects_unknown_mode(self):
        with pytest.raises(ValidationError):
            CreateAppPayload.model_validate({"name": "X", "mode": "not-a-mode"})


class TestAgentModeRejectedAtGenericEntry:
    """agent-node-placement: POST /apps no longer auto-picks a node for agent mode."""

    def test_agent_mode_raises_agent_mode_not_supported_here(self, app):
        from inspect import unwrap
        from unittest.mock import Mock

        from controllers.console.agent.error import AgentModeNotSupportedHereHTTPError
        from controllers.console.app.app import AppListApi

        api = AppListApi()
        with app.test_request_context("/apps", method="POST", json={"name": "X", "mode": "agent"}):
            with pytest.raises(AgentModeNotSupportedHereHTTPError) as exc:
                unwrap(api.post)(api, session=Mock(), current_tenant_id="tenant-1", current_user=Mock(id="acc-1"))

        assert exc.value.error_code == "agent_mode_not_supported_here"
        assert exc.value.code == 422

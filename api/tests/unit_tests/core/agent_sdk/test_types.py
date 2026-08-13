from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.agent_sdk.types import TaskPayload, TokenUsage
from models.agent_config_entities import AgentSoulConfig, AgentSoulSdkConfig


def test_agent_soul_config_adds_default_sdk_config() -> None:
    config = AgentSoulConfig.model_validate({})

    assert config.sdk.max_turns == 200
    assert config.sdk.max_budget_tokens is None
    assert config.sdk.effort == "high"
    assert config.sdk.permission_mode == "default"
    assert config.sdk.allowed_tools == []
    assert config.sdk.disallowed_tools == []


def test_agent_soul_sdk_config_rejects_bypass_permissions() -> None:
    with pytest.raises(ValidationError, match="bypassPermissions"):
        AgentSoulSdkConfig.model_validate({"permission_mode": "bypassPermissions"})


def test_task_payload_forbids_plaintext_api_key() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        TaskPayload.model_validate(
            {
                "task_id": "task-1",
                "app_id": "app-1",
                "agent_id": "agent-1",
                "config_snapshot_id": "snapshot-1",
                "conversation_id": "conversation-1",
                "message_id": "message-1",
                "query": "hello",
                "tenant_id": "tenant-1",
                "user_id": "user-1",
                "user_type": "account",
                "invoke_from": "web_app",
                "created_at": 1723536000,
                "api_key": "sk-leaked",
            }
        )


def test_token_usage_total_defaults_to_sum_when_missing() -> None:
    usage = TokenUsage(input_tokens=3, output_tokens=5)

    assert usage.total_tokens == 8

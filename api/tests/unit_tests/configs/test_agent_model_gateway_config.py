from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from configs.extra.agent_model_gateway_config import AgentModelGatewayConfig


def test_disabled_gateway_allows_empty_connection() -> None:
    config = AgentModelGatewayConfig()

    assert config.AGENT_MODEL_GATEWAY_ENABLED is False
    assert config.AGENT_MODEL_GATEWAY_BASE_URL is None
    assert config.AGENT_MODEL_GATEWAY_SIGNING_KEY is None


def test_enabled_gateway_normalizes_connection() -> None:
    config = AgentModelGatewayConfig(
        AGENT_MODEL_GATEWAY_ENABLED=True,
        AGENT_MODEL_GATEWAY_BASE_URL="  https://model-gateway.internal/  ",
        AGENT_MODEL_GATEWAY_SIGNING_KEY="  model-gateway-signing-key-at-least-32-bytes  ",
        AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL=" https://litellm.internal/v1/messages ",
        AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN=" litellm-token ",
        AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID=" logical-claude ",
        AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS=" litellm-claude-alias ",
    )

    assert config.AGENT_MODEL_GATEWAY_BASE_URL == "https://model-gateway.internal"
    assert config.AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL == "https://litellm.internal/v1/messages"
    assert config.AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID == "logical-claude"
    assert config.AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS == "litellm-claude-alias"
    assert isinstance(config.AGENT_MODEL_GATEWAY_SIGNING_KEY, SecretStr)
    assert isinstance(config.AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN, SecretStr)
    assert config.AGENT_MODEL_GATEWAY_SIGNING_KEY.get_secret_value() == "model-gateway-signing-key-at-least-32-bytes"
    assert "model-gateway-signing-key" not in repr(config)
    assert "model-gateway-signing-key" not in config.model_dump_json()
    assert "litellm-token" not in repr(config)
    assert "litellm-token" not in config.model_dump_json()


def test_enabled_gateway_requires_url_and_signing_key() -> None:
    with pytest.raises(ValidationError, match="control-plane settings are required"):
        AgentModelGatewayConfig(AGENT_MODEL_GATEWAY_ENABLED=True)


def test_enabled_control_plane_does_not_require_gateway_process_settings() -> None:
    config = AgentModelGatewayConfig(
        AGENT_MODEL_GATEWAY_ENABLED=True,
        AGENT_MODEL_GATEWAY_BASE_URL="https://model-gateway.internal",
        AGENT_MODEL_GATEWAY_SIGNING_KEY="model-gateway-signing-key-at-least-32-bytes",
    )

    assert config.AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL is None
    assert config.AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID is None


@pytest.mark.parametrize(
    "base_url",
    [
        "model-gateway.internal",
        "ftp://model-gateway.internal",
        "https://user:password@model-gateway.internal",
        "https://model-gateway.internal?tenant=x",
        "https://model-gateway.internal#fragment",
    ],
)
def test_gateway_rejects_unsafe_base_url(base_url: str) -> None:
    with pytest.raises(ValidationError):
        AgentModelGatewayConfig(AGENT_MODEL_GATEWAY_BASE_URL=base_url)


def test_gateway_rejects_short_signing_key() -> None:
    with pytest.raises(ValidationError):
        AgentModelGatewayConfig(AGENT_MODEL_GATEWAY_SIGNING_KEY="too-short")


@pytest.mark.parametrize(
    "field",
    [
        "AGENT_MODEL_GATEWAY_SIGNING_KID",
        "AGENT_MODEL_GATEWAY_ISSUER",
        "AGENT_MODEL_GATEWAY_AUDIENCE",
        "AGENT_MODEL_GATEWAY_BIND_HOST",
    ],
)
def test_gateway_rejects_blank_required_labels(field: str) -> None:
    with pytest.raises(ValidationError):
        AgentModelGatewayConfig(**{field: "   "})


def test_gateway_normalizes_required_labels_and_limits_ttl() -> None:
    config = AgentModelGatewayConfig(
        AGENT_MODEL_GATEWAY_SIGNING_KID=" kid-1 ",
        AGENT_MODEL_GATEWAY_ISSUER=" issuer ",
        AGENT_MODEL_GATEWAY_AUDIENCE=" audience ",
    )
    assert config.AGENT_MODEL_GATEWAY_SIGNING_KID == "kid-1"
    assert config.AGENT_MODEL_GATEWAY_ISSUER == "issuer"
    assert config.AGENT_MODEL_GATEWAY_AUDIENCE == "audience"
    assert config.AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS == 300
    with pytest.raises(ValidationError):
        AgentModelGatewayConfig(AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS=86_401)

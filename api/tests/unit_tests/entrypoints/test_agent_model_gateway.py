from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from pydantic import SecretStr

from entrypoints import agent_model_gateway


def _config(**overrides: object) -> SimpleNamespace:
    values = {
        "AGENT_MODEL_GATEWAY_ENABLED": True,
        "AGENT_MODEL_GATEWAY_SIGNING_KEY": SecretStr("signing-key-at-least-32-bytes-long"),
        "AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL": "https://litellm.internal/v1/messages",
        "AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN": SecretStr("litellm-token"),
        "AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID": "logical-claude",
        "AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS": "litellm-claude-alias",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "AGENT_MODEL_GATEWAY_SIGNING_KID": "gateway-v1",
        "AGENT_MODEL_GATEWAY_ISSUER": "issuer",
        "AGENT_MODEL_GATEWAY_AUDIENCE": "audience",
        "AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS": 300,
        "AGENT_MODEL_GATEWAY_CONNECT_TIMEOUT_SECONDS": 5.0,
        "AGENT_MODEL_GATEWAY_STREAM_TIMEOUT_SECONDS": 1200.0,
        "AGENT_MODEL_GATEWAY_REQUEST_BODY_LIMIT_BYTES": 1024,
        "AGENT_MODEL_GATEWAY_BODY_TIMEOUT_SECONDS": 30.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.parametrize(
    "overrides",
    [
        {"AGENT_MODEL_GATEWAY_SIGNING_KEY": None},
        {"AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL": None},
        {"AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN": None},
        {"AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID": None},
        {"AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS": None},
    ],
)
def test_build_app_fails_closed_for_missing_process_configuration(overrides: dict[str, object]) -> None:
    with patch.object(agent_model_gateway, "dify_config", _config(**overrides)):
        with pytest.raises(SystemExit):
            agent_model_gateway.build_app()


def test_build_app_composes_logical_model_and_downstream_alias_separately() -> None:
    engine = Mock()
    application = Mock()
    application.on_cleanup = []
    with (
        patch.object(
            agent_model_gateway,
            "dify_config",
            _config(AGENT_MODEL_GATEWAY_ENABLED=False, AGENT_MODEL_GATEWAY_BASE_URL=None),
        ),
        patch.object(agent_model_gateway, "create_engine", return_value=engine),
        patch.object(agent_model_gateway, "sessionmaker", return_value=Mock()) as sessionmaker_mock,
        patch.object(agent_model_gateway, "RuntimeTokenService", return_value=Mock()) as verifier_cls,
        patch.object(agent_model_gateway, "TrustedCurrentIdentityResolver", return_value=Mock()) as resolver_cls,
        patch.object(agent_model_gateway, "LiteLLMHttpAdapter", return_value=Mock()) as upstream_cls,
        patch.object(agent_model_gateway, "create_gateway_app", return_value=application) as create_app,
    ):
        assert agent_model_gateway.build_app() is application

    sessionmaker_mock.assert_called_once_with(bind=engine, expire_on_commit=False)
    verifier_cls.assert_called_once()
    assert resolver_cls.call_args.kwargs["logical_model_id"] == "logical-claude"
    assert upstream_cls.call_args.kwargs["connect_timeout_seconds"] == 5.0
    assert create_app.call_args.kwargs["downstream_model_alias"] == "litellm-claude-alias"
    assert application.on_cleanup

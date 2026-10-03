from __future__ import annotations

import asyncio

import pytest

from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
from core.agent_sdk.node.model_proxy.availability import (
    probe_litellm_model,
    validate_litellm_model_credentials,
)
from core.agent_sdk.node.model_proxy.errors import ProviderRequestError
from graphon.model_runtime.errors.validate import CredentialsValidateFailedError


class _Handler:
    proxy_configured = True
    client = None

    async def close(self) -> None:
        return None


def test_aihubmix_availability_probe_uses_litellm_route_for_the_model_name() -> None:
    observed: dict[str, object] = {}

    async def call(**kwargs):
        observed.update(kwargs)
        return {"id": "msg", "type": "message", "content": [{"type": "text", "text": "ok"}]}

    async def run():
        await probe_litellm_model(
            tenant_id="tenant-1",
            model="Gemini-3-Flash-Preview-joybuilder",
            credentials={"api_key": "secret", "api_url": "https://gateway.example"},
            adapter=LiteLLMMessagesAdapter(call=call, http_handler=_Handler()),
        )

    asyncio.run(run())
    assert observed["model"] == "Gemini-3-Flash-Preview-joybuilder"
    assert observed["custom_llm_provider"] == "gemini"
    assert observed["api_base"] == "https://gateway.example/gemini"
    assert observed["api_key"] == "secret"
    assert observed["messages"] == [{"role": "user", "content": "hi"}]


def test_aihubmix_availability_check_reports_provider_rejection_without_the_secret() -> None:
    async def call(**_kwargs):
        import litellm

        raise litellm.BadRequestError(message="secret model missing", model="GLM-5.2", llm_provider="openai")

    with pytest.raises(CredentialsValidateFailedError) as raised:
        validate_litellm_model_credentials(
            tenant_id="tenant-1",
            model="GLM-5.2",
            credentials={"api_key": "secret", "api_url": "https://gateway.example"},
            adapter=LiteLLMMessagesAdapter(call=call, http_handler=_Handler()),
        )
    assert str(raised.value) == ProviderRequestError.code
    assert "secret" not in str(raised.value)

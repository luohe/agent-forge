from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.agent_sdk.node.model_proxy.adapters.provider_credentials import ProviderCredentialAdapterRegistry
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, ProviderUnsupportedError
from core.agent_sdk.node.model_proxy.provider_capabilities import (
    BUILTIN_AIHUBMIX_PROVIDER,
    provider_capability,
    uses_litellm,
)
from core.agent_sdk.node.model_proxy.request_models import MessagesRequest
from core.helper.ssrf_proxy import validate_outbound_url
from core.tools.errors import ToolSSRFError


def test_messages_request_forwards_protocol_fields_litellm_owns() -> None:
    request = MessagesRequest.model_validate(
        {
            "model": "logical",
            "max_tokens": 16,
            "temperature": 1.1,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "thinking", "thinking": "step", "signature": "sig"},
                        {"type": "image", "source": {"type": "url", "url": "https://example.com/a.png"}},
                        {"type": "compaction", "content": "summary"},
                    ],
                }
            ],
            "future_field": {"effort": "max"},
        }
    )
    payload = request.passthrough_payload()
    assert payload["temperature"] == 1.1
    assert payload["future_field"] == {"effort": "max"}
    assert payload["messages"][0]["content"][2]["type"] == "compaction"


def test_messages_request_forwards_image_and_document_blocks() -> None:
    request = MessagesRequest.model_validate(
        {
            "max_tokens": 16,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "look"},
                        {
                            "type": "image",
                            "source": {"type": "url", "url": "https://example.com/a.png"},
                        },
                        {
                            "type": "document",
                            "source": {"type": "base64", "media_type": "application/pdf", "data": "abc"},
                            "title": "spec.pdf",
                        },
                    ],
                }
            ],
        }
    )
    payload = request.passthrough_payload()
    blocks = payload["messages"][0]["content"]
    assert blocks[1]["type"] == "image"
    assert blocks[1]["source"]["url"] == "https://example.com/a.png"
    assert blocks[2]["title"] == "spec.pdf"


def test_litellm_registry_accepts_aihubmix_and_litellm_whitelist() -> None:
    registry = ProviderCredentialAdapterRegistry()
    assert registry.get(BUILTIN_AIHUBMIX_PROVIDER) is registry.get("aihubmix")
    assert uses_litellm(BUILTIN_AIHUBMIX_PROVIDER) is True
    assert uses_litellm("aihubmix") is True
    assert uses_litellm("langgenius/anthropic/anthropic") is False
    assert provider_capability("anthropic") is None
    # agent-model-config ADR-3：配置库泛型 provider（litellm 字符串）同样经 LiteLLM 出站。
    assert uses_litellm("anthropic") is True
    assert uses_litellm("openai") is True
    assert uses_litellm("gemini") is True


@pytest.mark.parametrize("provider", ["openai", "anthropic", "gemini"])
def test_provider_registry_accepts_litellm_whitelist_providers(provider) -> None:
    from core.agent_sdk.node.model_proxy.adapters.provider_credentials import GenericLitellmCredentialAdapter

    adapter = ProviderCredentialAdapterRegistry().get(provider)
    assert isinstance(adapter, GenericLitellmCredentialAdapter)
    assert adapter.litellm_provider == provider


@pytest.mark.parametrize(
    "provider",
    [
        "langgenius/anthropic/anthropic",
        "langgenius/openai/openai",
        "azure",
        "unknown-provider",
    ],
)
def test_provider_registry_rejects_unknown_providers(provider) -> None:
    with pytest.raises(ProviderUnsupportedError):
        ProviderCredentialAdapterRegistry().get(provider)


def test_provider_capability_registers_only_aihubmix_aliases() -> None:
    capability = provider_capability(BUILTIN_AIHUBMIX_PROVIDER)
    assert capability is not None
    assert capability.aliases == {BUILTIN_AIHUBMIX_PROVIDER, "aihubmix"}
    assert provider_capability("anthropic") is None


@pytest.mark.parametrize(
    ("model", "litellm_provider", "api_base"),
    [
        ("claude-sonnet-4", "anthropic", "https://gateway.example"),
        ("GLM-5.2", "openai", "https://gateway.example/v1"),
        ("gpt-5.6-sol", "openai", "https://gateway.example/v1"),
        ("o3-pro", "openai", "https://gateway.example/v1"),
        ("gemini-2.5-pro", "gemini", "https://gateway.example/gemini"),
        ("Gemini-3-Flash-Preview-joybuilder", "gemini", "https://gateway.example/gemini"),
        ("Claude-Sonnet-4", "anthropic", "https://gateway.example"),
        ("gemini-2.5-pro-nothink", "openai", "https://gateway.example/v1"),
        ("Gemini-2.5-Pro-NoThink", "openai", "https://gateway.example/v1"),
        ("gemini-2.5-search", "openai", "https://gateway.example/v1"),
    ],
)
def test_aihubmix_schema_selects_provider_and_base_by_model_name(model, litellm_provider, api_base) -> None:
    credential = (
        ProviderCredentialAdapterRegistry()
        .get("aihubmix")
        .adapt(
            "tenant",
            {"api_key": "enc", "api_url": " https://gateway.example/ "},
            lambda _tenant, value: f"dec-{value}",
            model=model,
        )
    )
    assert credential.api_key == "dec-enc"
    assert credential.litellm_provider == litellm_provider
    assert credential.api_base == api_base


def test_aihubmix_custom_url_and_missing_url_fallback() -> None:
    adapter = ProviderCredentialAdapterRegistry().get(BUILTIN_AIHUBMIX_PROVIDER)
    custom = adapter.adapt(
        "tenant",
        {"api_key": "enc", "api_url": "__custom__", "api_url_custom": "https://gw.example"},
        lambda _tenant, value: value,
        model="GLM-5.2",
    )
    assert custom.api_base == "https://gw.example/v1"
    assert custom.litellm_provider == "openai"

    fallback = adapter.adapt("tenant", {"api_key": "enc"}, lambda _tenant, value: value, model="claude-sonnet-4")
    assert fallback.api_base == "https://aihubmix.com"
    assert fallback.litellm_provider == "anthropic"

    with pytest.raises(CredentialUnavailableError):
        adapter.adapt("tenant", {"api_url": "https://gateway.example"}, lambda _tenant, value: value, model="GLM-5.2")


def test_generic_litellm_adapter_decrypts_and_keeps_provider_identity() -> None:
    from core.agent_sdk.node.model_proxy.adapters.provider_credentials import GenericLitellmCredentialAdapter

    adapter = ProviderCredentialAdapterRegistry().get("gemini")
    assert isinstance(adapter, GenericLitellmCredentialAdapter)
    credential = adapter.adapt(
        "tenant",
        {
            "api_key": "e:key",
            "api_base": "e:https://gw.example/v1",
            "extra_headers": {"APP-Code": "e:Dify2025", "X-Blank": ""},
        },
        lambda _tenant, value: value.removeprefix("e:"),
        model="gemini-2.5-pro",
    )
    assert credential.api_key == "key"
    assert credential.litellm_provider == "gemini"
    assert credential.api_base == "https://gw.example/v1"
    assert credential.extra_headers == {"APP-Code": "Dify2025"}


def test_generic_litellm_adapter_minimal_shape() -> None:
    adapter = ProviderCredentialAdapterRegistry().get("deepseek")
    credential = adapter.adapt("tenant", {"api_key": "e:k"}, lambda _t, v: "plain", model="deepseek-chat")
    assert credential.api_key == "plain"
    assert credential.litellm_provider == "deepseek"
    assert credential.api_base is None
    assert credential.extra_headers is None


@pytest.mark.parametrize(
    "payload",
    [
        {"messages": [], "max_tokens": 0},
        {"messages": [], "max_tokens": True},
        {"max_tokens": 1},
        {"messages": {}, "max_tokens": 1},
        {"messages": [], "max_tokens": 1, "api_key": "stolen"},
        {"messages": [], "max_tokens": 1, "extra_headers": {"anthropic-beta": "x"}},
        {"messages": [], "max_tokens": 1, "client": {}},
    ],
)
def test_messages_request_rejects_envelope_and_server_owned_fields(payload) -> None:
    with pytest.raises(ValidationError):
        MessagesRequest.model_validate(payload)


def test_outbound_url_validation_blocks_explicit_private_addresses_without_dns(monkeypatch) -> None:
    for url in ("http://127.0.0.1:8080", "http://169.254.169.254/latest", "http://[::1]"):
        with pytest.raises(ToolSSRFError):
            validate_outbound_url(url)
    assert validate_outbound_url("https://unresolved.example/v1") == "https://unresolved.example/v1"

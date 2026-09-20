from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.agent_sdk.node.model_proxy.adapters.provider_credentials import ProviderCredentialAdapterRegistry
from core.agent_sdk.node.model_proxy.contracts import ProviderRoute
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, ProviderUnsupportedError
from core.agent_sdk.node.model_proxy.provider_capabilities import (
    BUILTIN_ANTHROPIC_PROVIDER,
    BUILTIN_AZURE_OPENAI_PROVIDER,
    BUILTIN_DEEPSEEK_PROVIDER,
    BUILTIN_GEMINI_PROVIDER,
    BUILTIN_OPENAI_PROVIDER,
    CredentialScope,
    provider_capability,
)
from core.agent_sdk.node.model_proxy.request_models import MessagesRequest
from core.helper.ssrf_proxy import validate_outbound_url
from core.tools.errors import ToolSSRFError


@pytest.mark.parametrize(
    ("canonical", "short"),
    [
        (BUILTIN_ANTHROPIC_PROVIDER, "anthropic"),
        (BUILTIN_OPENAI_PROVIDER, "openai"),
        (BUILTIN_AZURE_OPENAI_PROVIDER, "azure_openai"),
        (BUILTIN_GEMINI_PROVIDER, "google"),
        (BUILTIN_DEEPSEEK_PROVIDER, "deepseek"),
    ],
)
def test_provider_registry_accepts_only_canonical_and_real_short_aliases(canonical, short) -> None:
    registry = ProviderCredentialAdapterRegistry()
    assert registry.get(canonical) is registry.get(short)


@pytest.mark.parametrize(
    "provider",
    ["langgenius/openai", f"{BUILTIN_OPENAI_PROVIDER}:latest", "azure", "gemini", "unknown-provider"],
)
def test_provider_registry_rejects_nonstandard_aliases(provider) -> None:
    with pytest.raises(ProviderUnsupportedError):
        ProviderCredentialAdapterRegistry().get(provider)


@pytest.mark.parametrize(
    ("provider", "scopes"),
    [
        (BUILTIN_ANTHROPIC_PROVIDER, (CredentialScope.MODEL, CredentialScope.PROVIDER)),
        (BUILTIN_OPENAI_PROVIDER, (CredentialScope.MODEL, CredentialScope.PROVIDER)),
        (BUILTIN_AZURE_OPENAI_PROVIDER, (CredentialScope.MODEL,)),
        (BUILTIN_GEMINI_PROVIDER, (CredentialScope.PROVIDER,)),
        (BUILTIN_DEEPSEEK_PROVIDER, (CredentialScope.PROVIDER,)),
    ],
)
def test_provider_capability_declares_credential_scope_order(provider, scopes) -> None:
    capability = provider_capability(provider)
    assert capability is not None
    assert capability.credential_scopes == scopes
    assert ProviderCredentialAdapterRegistry().get(provider).credential_scopes == frozenset(scopes)


def test_openai_schema_normalizes_endpoint_and_selects_protocol() -> None:
    adapter = ProviderCredentialAdapterRegistry().get("openai")
    responses = adapter.adapt(
        "tenant",
        {
            "openai_api_key": "enc",
            "openai_api_base": " https://gateway.example ",
            "openai_organization": " org ",
        },
        lambda _tenant, value: f"dec-{value}",
    )
    assert responses.api_key == "dec-enc"
    assert responses.api_base == "https://gateway.example/v1"
    assert responses.provider_options == {"organization": "org"}
    assert responses.route is ProviderRoute.RESPONSES

    chat = adapter.adapt(
        "tenant",
        {"openai_api_key": "enc", "openai_api_base": "https://gateway.example/custom", "api_protocol": "chat"},
        lambda _tenant, value: value,
    )
    assert chat.api_base == "https://gateway.example/custom"
    assert chat.route is ProviderRoute.CHAT_COMPLETIONS

    no_endpoint = adapter.adapt(
        "tenant", {"openai_api_key": "enc", "openai_api_base": " "}, lambda _tenant, value: value
    )
    assert no_endpoint.api_base is None
    with pytest.raises(CredentialUnavailableError):
        adapter.adapt("tenant", {"openai_api_key": "enc", "api_protocol": "anthropic"}, lambda _tenant, value: value)


def test_azure_api_key_schema_uses_official_fields() -> None:
    credential = (
        ProviderCredentialAdapterRegistry()
        .get("azure_openai")
        .adapt(
            "tenant",
            {
                "openai_api_base": "https://azure.example",
                "openai_api_key": "encrypted-key",
                "openai_api_version": "2024-10-21",
                "base_model_name": "gpt-4o",
            },
            lambda _tenant, value: f"decrypted-{value}",
        )
    )
    assert credential.api_key == "decrypted-encrypted-key"
    assert credential.api_base == "https://azure.example"
    assert credential.provider_options == {"api_version": "2024-10-21", "base_model": "gpt-4o"}
    assert credential.route is ProviderRoute.CHAT_COMPLETIONS


def test_azure_entra_schema_decrypts_secret_and_builds_explicit_token_provider() -> None:
    registry = ProviderCredentialAdapterRegistry()
    azure = registry.get("azure_openai")
    captured: dict[str, str] = {}

    def token_provider(tenant_id: str, client_id: str, secret: str):
        captured.update(tenant_id=tenant_id, client_id=client_id, secret=secret)
        return lambda: "token"

    object.__setattr__(azure, "token_provider_factory", token_provider)
    credential = azure.adapt(
        "tenant",
        {
            "openai_api_base": "https://azure.example",
            "auth_method": "entra_id_service_principal",
            "azure_client_id": "client",
            "azure_tenant_id": "azure-tenant",
            "azure_client_secret": "encrypted-secret",
            "base_model_name": "gpt-5",
        },
        lambda _tenant, value: f"decrypted-{value}",
    )
    assert credential.api_key is None
    assert captured == {"tenant_id": "azure-tenant", "client_id": "client", "secret": "decrypted-encrypted-secret"}
    assert credential.provider_options["api_version"] == "2025-04-01-preview"
    assert credential.provider_options["base_model"] == "gpt-5"
    assert credential.provider_options["azure_ad_token_provider"]() == "token"
    assert credential.route is ProviderRoute.RESPONSES


@pytest.mark.parametrize("missing", ["openai_api_base", "base_model_name"])
def test_azure_requires_base_and_base_model(missing) -> None:
    values = {
        "openai_api_base": "https://azure.example",
        "openai_api_key": "enc",
        "base_model_name": "gpt-4o",
    }
    values.pop(missing)
    with pytest.raises(CredentialUnavailableError):
        ProviderCredentialAdapterRegistry().get("azure_openai").adapt("tenant", values, lambda _tenant, value: value)


def test_gemini_and_deepseek_use_official_schemas_and_blank_endpoints_are_none() -> None:
    registry = ProviderCredentialAdapterRegistry()
    gemini = registry.get("google").adapt(
        "tenant", {"google_api_key": "enc", "google_base_url": " "}, lambda _tenant, value: value
    )
    assert (gemini.litellm_provider, gemini.api_base) == ("gemini", None)

    deepseek = registry.get("deepseek").adapt(
        "tenant", {"api_key": "enc", "endpoint_url": " "}, lambda _tenant, value: value
    )
    assert (deepseek.litellm_provider, deepseek.api_base) == ("deepseek", None)
    assert deepseek.route is ProviderRoute.CHAT_COMPLETIONS


def test_provider_registry_does_not_fallback_across_providers() -> None:
    with pytest.raises(CredentialUnavailableError):
        ProviderCredentialAdapterRegistry().get("google").adapt(
            "tenant", {"openai_api_key": "wrong-provider-secret"}, lambda _tenant, value: value
        )


def test_messages_request_preserves_known_protocol_fields_and_rejects_invalid_nested_data() -> None:
    request = MessagesRequest.model_validate(
        {
            "model": "logical",
            "max_tokens": 128,
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "hi", "cache_control": {"type": "ephemeral", "ttl": "5m"}}],
                }
            ],
            "tools": [{"name": "lookup", "description": "Lookup", "input_schema": {"type": "object"}}],
            "thinking": {"type": "enabled", "budget_tokens": 64},
            "context_management": {"edits": []},
            "output_config": {"effort": "high", "format": {"type": "json_schema"}},
            "service_tier": "auto",
        }
    )
    payload = request.passthrough_payload()
    assert payload["context_management"] == {"edits": []}
    assert payload["tools"][0]["input_schema"] == {"type": "object"}
    with pytest.raises(ValidationError):
        MessagesRequest.model_validate({"messages": [{"role": "system", "content": "bad"}], "max_tokens": 1})
    with pytest.raises(ValidationError):
        MessagesRequest.model_validate({"messages": [], "max_tokens": True})


@pytest.mark.parametrize(
    "payload",
    [
        {"messages": [], "max_tokens": 0},
        {"messages": [], "max_tokens": 1, "temperature": True},
        {"messages": [], "max_tokens": 1, "temperature": 1.1},
        {"messages": [], "max_tokens": 1, "top_p": 0},
        {"messages": [], "max_tokens": 1, "top_k": True},
        {"messages": [], "max_tokens": 1, "top_k": 0},
        {"messages": [], "max_tokens": 1, "stop_sequences": [""]},
        {"messages": [{"role": "user", "content": [{"type": "text"}]}], "max_tokens": 1},
        {
            "messages": [{"role": "user", "content": [{"type": "tool_use", "id": "x", "name": "x", "input": {}}]}],
            "max_tokens": 1,
        },
        {
            "messages": [
                {
                    "role": "assistant",
                    "content": [{"type": "tool_result", "tool_use_id": "x", "content": "ok"}],
                }
            ],
            "max_tokens": 1,
        },
    ],
)
def test_messages_request_rejects_invalid_numeric_and_content_contracts(payload) -> None:
    with pytest.raises(ValidationError):
        MessagesRequest.model_validate(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"messages": [], "max_tokens": 1, "unknown_top_level": True},
        {
            "messages": [{"role": "user", "content": [{"type": "text", "text": "hi", "unknown_block": True}]}],
            "max_tokens": 1,
        },
        {
            "messages": [],
            "max_tokens": 1,
            "tools": [{"name": "lookup", "input_schema": {"type": "object"}, "unknown_tool": True}],
        },
    ],
)
def test_messages_request_rejects_unknown_top_level_and_nested_fields(payload) -> None:
    with pytest.raises(ValidationError):
        MessagesRequest.model_validate(payload)


def test_outbound_url_validation_blocks_explicit_private_addresses_without_dns(monkeypatch) -> None:
    for url in ("http://127.0.0.1:8080", "http://169.254.169.254/latest", "http://[::1]"):
        with pytest.raises(ToolSSRFError):
            validate_outbound_url(url)
    assert validate_outbound_url("https://unresolved.example/v1") == "https://unresolved.example/v1"

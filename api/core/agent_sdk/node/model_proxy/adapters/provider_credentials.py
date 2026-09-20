"""Explicit adapters from Dify provider credential schemas to LiteLLM routes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from core.agent_sdk.node.model_proxy.contracts import ProviderCredential, ProviderRoute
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


class SecretDecryptor(Protocol):
    def __call__(self, tenant_id: str, token: str, /) -> str: ...


class ProviderCredentialAdapter(Protocol):
    @property
    def aliases(self) -> frozenset[str]: ...

    @property
    def credential_scopes(self) -> frozenset[CredentialScope]: ...

    def adapt(self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor) -> ProviderCredential: ...


def _required_text(values: Mapping[str, Any], field: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CredentialUnavailableError(f"{field} is missing")
    return value.strip()


def _optional_text(values: Mapping[str, Any], field: str) -> str | None:
    value = values.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise CredentialUnavailableError(f"{field} is invalid")
    return value.strip() or None


def _secret(tenant_id: str, values: Mapping[str, Any], field: str, decrypt: SecretDecryptor) -> str:
    encrypted = _required_text(values, field)
    try:
        value = decrypt(tenant_id, encrypted).strip()
    except Exception as error:
        raise CredentialUnavailableError(f"{field} cannot be decrypted") from error
    if not value:
        raise CredentialUnavailableError(f"{field} is missing")
    return value


def _normalize_openai_base(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlsplit(value.rstrip("/"))
    path = parsed.path.rstrip("/")
    if not path:
        path = "/v1"
    return urlunsplit((parsed.scheme, parsed.netloc, path, parsed.query, parsed.fragment))


@dataclass(frozen=True, slots=True)
class SchemaCredentialAdapter:
    aliases: frozenset[str]
    credential_scopes: frozenset[CredentialScope]
    litellm_provider: str
    api_key_field: str
    api_base_field: str | None = None
    route: ProviderRoute = ProviderRoute.ANTHROPIC_MESSAGES

    def adapt(self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor) -> ProviderCredential:
        api_key = _secret(tenant_id, values, self.api_key_field, decrypt)
        api_base = _optional_text(values, self.api_base_field) if self.api_base_field else None
        return ProviderCredential(api_key, self.litellm_provider, api_base, route=self.route)


@dataclass(frozen=True, slots=True)
class OpenAICredentialAdapter:
    aliases: frozenset[str]
    credential_scopes: frozenset[CredentialScope]

    def adapt(self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor) -> ProviderCredential:
        protocol = _optional_text(values, "api_protocol") or "responses"
        routes = {"responses": ProviderRoute.RESPONSES, "chat": ProviderRoute.CHAT_COMPLETIONS}
        try:
            route = routes[protocol]
        except KeyError as error:
            raise CredentialUnavailableError("api_protocol must be responses or chat") from error
        options: dict[str, Any] = {}
        organization = _optional_text(values, "openai_organization")
        if organization is not None:
            options["organization"] = organization
        return ProviderCredential(
            _secret(tenant_id, values, "openai_api_key", decrypt),
            "openai",
            _normalize_openai_base(_optional_text(values, "openai_api_base")),
            options,
            route,
        )


@dataclass(frozen=True, slots=True)
class AzureOpenAICredentialAdapter:
    aliases: frozenset[str]
    credential_scopes: frozenset[CredentialScope]
    token_provider_factory: Callable[[str, str, str], Callable[[], str]]

    def adapt(self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor) -> ProviderCredential:
        api_base = _required_text(values, "openai_api_base").rstrip("/")
        base_model = _required_text(values, "base_model_name")
        options: dict[str, Any] = {"base_model": base_model}
        api_version = _optional_text(values, "openai_api_version") or "2025-04-01-preview"
        options["api_version"] = api_version
        auth_method = _optional_text(values, "auth_method") or "api_key"
        api_key: str | None = None
        if auth_method == "api_key":
            api_key = _secret(tenant_id, values, "openai_api_key", decrypt)
        elif auth_method == "entra_id_service_principal":
            client_id = _required_text(values, "azure_client_id")
            azure_tenant_id = _required_text(values, "azure_tenant_id")
            client_secret = _secret(tenant_id, values, "azure_client_secret", decrypt)
            options["azure_ad_token_provider"] = self.token_provider_factory(azure_tenant_id, client_id, client_secret)
        else:
            raise CredentialUnavailableError("auth_method is unsupported")
        route = ProviderRoute.RESPONSES if _azure_uses_responses(base_model) else ProviderRoute.CHAT_COMPLETIONS
        return ProviderCredential(api_key, "azure", api_base, options, route)


def _azure_uses_responses(base_model: str) -> bool:
    return "codex" in base_model or (base_model.startswith("gpt-5") and "chat" not in base_model)


def _azure_token_provider(tenant_id: str, client_id: str, client_secret: str) -> Callable[[], str]:
    from azure.identity import ClientSecretCredential, get_bearer_token_provider

    credential = ClientSecretCredential(tenant_id=tenant_id, client_id=client_id, client_secret=client_secret)
    return get_bearer_token_provider(credential, "https://cognitiveservices.azure.com/.default")


class ProviderCredentialAdapterRegistry:
    """Explicit registry extension point; unknown plugin schemas are never inferred."""

    def __init__(self, adapters: tuple[ProviderCredentialAdapter, ...] | None = None) -> None:
        adapters = adapters or default_provider_adapters()
        self._by_provider: dict[str, ProviderCredentialAdapter] = {}
        for adapter in adapters:
            for alias in adapter.aliases:
                if alias in self._by_provider:
                    raise ValueError(f"duplicate provider credential adapter: {alias}")
                self._by_provider[alias] = adapter

    def get(self, provider: str) -> ProviderCredentialAdapter:
        try:
            return self._by_provider[provider]
        except KeyError as error:
            raise ProviderUnsupportedError(provider) from error


def _aliases(provider: str) -> frozenset[str]:
    capability = provider_capability(provider)
    if capability is None:
        raise ValueError(f"provider capability is not registered: {provider}")
    return capability.aliases


def _credential_scopes(provider: str) -> frozenset[CredentialScope]:
    capability = provider_capability(provider)
    if capability is None:
        raise ValueError(f"provider capability is not registered: {provider}")
    return frozenset(capability.credential_scopes)


def default_provider_adapters() -> tuple[ProviderCredentialAdapter, ...]:
    return (
        SchemaCredentialAdapter(
            _aliases(BUILTIN_ANTHROPIC_PROVIDER),
            _credential_scopes(BUILTIN_ANTHROPIC_PROVIDER),
            "anthropic",
            "anthropic_api_key",
            "anthropic_api_url",
        ),
        OpenAICredentialAdapter(
            _aliases(BUILTIN_OPENAI_PROVIDER), _credential_scopes(BUILTIN_OPENAI_PROVIDER)
        ),
        AzureOpenAICredentialAdapter(
            _aliases(BUILTIN_AZURE_OPENAI_PROVIDER),
            _credential_scopes(BUILTIN_AZURE_OPENAI_PROVIDER),
            _azure_token_provider,
        ),
        SchemaCredentialAdapter(
            _aliases(BUILTIN_GEMINI_PROVIDER),
            _credential_scopes(BUILTIN_GEMINI_PROVIDER),
            "gemini",
            "google_api_key",
            "google_base_url",
        ),
        SchemaCredentialAdapter(
            _aliases(BUILTIN_DEEPSEEK_PROVIDER),
            _credential_scopes(BUILTIN_DEEPSEEK_PROVIDER),
            "deepseek",
            "api_key",
            "endpoint_url",
            ProviderRoute.CHAT_COMPLETIONS,
        ),
    )

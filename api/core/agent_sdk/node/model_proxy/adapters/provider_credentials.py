"""Adapt Aihubmix credentials onto LiteLLM."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.agent_sdk.node.model_proxy.contracts import ProviderCredential
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, ProviderUnsupportedError
from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_AIHUBMIX_PROVIDER, provider_capability

_DEFAULT_API_URL = "https://aihubmix.com"


class SecretDecryptor(Protocol):
    def __call__(self, tenant_id: str, token: str, /) -> str: ...


class ProviderCredentialAdapter(Protocol):
    @property
    def aliases(self) -> frozenset[str]: ...

    def adapt(
        self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor, *, model: str
    ) -> ProviderCredential: ...


def _required_text(values: Mapping[str, Any], field: str) -> str:
    value = values.get(field)
    if not isinstance(value, str) or not value.strip():
        raise CredentialUnavailableError(f"{field} is missing")
    return value.strip()


def _secret(tenant_id: str, values: Mapping[str, Any], field: str, decrypt: SecretDecryptor) -> str:
    encrypted = _required_text(values, field)
    try:
        value = decrypt(tenant_id, encrypted).strip()
    except Exception as error:
        raise CredentialUnavailableError(f"{field} cannot be decrypted") from error
    if not value:
        raise CredentialUnavailableError(f"{field} is missing")
    return value


def aihubmix_host(values: Mapping[str, Any]) -> str:
    """Bare host from Aihubmix's api_url select, matching the plugin's fallback."""
    selected = values.get("api_url")
    if selected == "__custom__":
        host = values.get("api_url_custom")
    else:
        host = selected
    if not isinstance(host, str) or not host.strip():
        return _DEFAULT_API_URL
    return host.strip().rstrip("/")


def aihubmix_target(model: str, host: str) -> tuple[str, str]:
    """Return LiteLLM provider and api_base for one Aihubmix model name.

    The installed plugin hosts Claude on the bare host, Gemini under /gemini, and
    every other name under /v1. Prefix and suffix checks use the lowercased name.
    The original model string is what gets sent upstream. Protocol conversion
    stays inside LiteLLM.
    """
    normalized = model.lower()
    if normalized.startswith("claude"):
        return "anthropic", host
    if normalized.startswith("gemini") and not (normalized.endswith("-nothink") or normalized.endswith("-search")):
        return "gemini", f"{host}/gemini"
    return "openai", f"{host}/v1"


@dataclass(frozen=True, slots=True)
class AihubmixCredentialAdapter:
    aliases: frozenset[str]

    def adapt(
        self, tenant_id: str, values: dict[str, Any], decrypt: SecretDecryptor, *, model: str
    ) -> ProviderCredential:
        litellm_provider, api_base = aihubmix_target(model, aihubmix_host(values))
        return ProviderCredential(
            _secret(tenant_id, values, "api_key", decrypt),
            litellm_provider,
            api_base,
        )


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


def default_provider_adapters() -> tuple[ProviderCredentialAdapter, ...]:
    return (AihubmixCredentialAdapter(_aliases(BUILTIN_AIHUBMIX_PROVIDER)),)

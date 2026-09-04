from __future__ import annotations

import inspect
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from core.agent_sdk.exceptions import CredentialNotFoundError
from core.plugin.impl.model_runtime_factory import create_plugin_model_assembly
from core.provider_manager import ProviderManager
from graphon.model_runtime.entities.model_entities import ModelType

ANTHROPIC_PROVIDER_KEY: Final[str] = "langgenius/anthropic/anthropic"


@dataclass(frozen=True)
class AnthropicRuntimeCredentials:
    """Resolved credentials for an Anthropic-compatible endpoint.

    Exactly one auth field carries the secret, and it decides which auth header
    the in-container Claude Code CLI uses:

    - ``api_key``  → ``ANTHROPIC_API_KEY``  → ``x-api-key`` header (official Anthropic)
    - ``auth_token`` → ``ANTHROPIC_AUTH_TOKEN`` → ``Authorization: Bearer`` (compat gateways)

    Compatible gateways (a plugin model with a custom endpoint) are reached over
    a bearer token, so their secret is surfaced as ``auth_token``; the official
    Anthropic provider uses ``api_key``. Callers inject whichever is set.
    """

    api_key: str | None = None
    api_url: str | None = None
    auth_token: str | None = None


def get_anthropic_api_key(tenant_id: str) -> str:
    provider_key = _get_provider_api_key(tenant_id)
    if provider_key:
        return provider_key

    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key

    raise CredentialNotFoundError(f"No Anthropic API key configured for tenant {tenant_id}")


# Credential-blob key aliases, tried in order. Plugin providers name these keys
# freely, so an Anthropic-compatible gateway may surface its endpoint as
# ``endpoint_url``/``base_url`` and its secret as ``api_key``/``auth_token``.
_ENDPOINT_KEYS: Final[tuple[str, ...]] = ("anthropic_api_url", "endpoint_url", "base_url", "api_base")
# Non-official secret keys (compatible gateways). The official Anthropic provider
# uses ``anthropic_api_key`` and is handled separately as an x-api-key.
_GATEWAY_SECRET_KEYS: Final[tuple[str, ...]] = ("api_key", "auth_token")


def get_anthropic_runtime_credentials(
    *,
    tenant_id: str,
    provider: str,
    model: str,
) -> AnthropicRuntimeCredentials:
    """Resolve runtime credentials for any Anthropic-compatible model.

    Not restricted to the official Anthropic provider: any plugin provider whose
    endpoint speaks the Anthropic protocol (a compatible gateway) is accepted.
    The credential blob's keys vary by plugin, so endpoint and secret are pulled
    from a small alias list.

    Auth-header selection is by the secret's *key name*, not by presence of an
    endpoint (the official provider legitimately allows an ``anthropic_api_url``
    proxy override): the official ``anthropic_api_key`` → ``api_key`` (x-api-key);
    a gateway secret (``api_key``/``auth_token``) → ``auth_token`` (bearer). Falls
    back to node-level env when the tenant has no resolvable credential.
    """
    credentials = _get_provider_credentials(tenant_id=tenant_id, provider=provider, model=model)
    if credentials:
        endpoint = _first_non_empty(credentials, _ENDPOINT_KEYS)
        official_key = _non_empty_string(credentials.get("anthropic_api_key"))
        # Official Anthropic provider → x-api-key (an optional proxy endpoint is fine).
        if official_key:
            return AnthropicRuntimeCredentials(api_key=official_key, api_url=endpoint)
        # A compatible gateway secret under any other key name → bearer token.
        gateway_secret = _first_non_empty(credentials, _GATEWAY_SECRET_KEYS)
        if gateway_secret:
            return AnthropicRuntimeCredentials(auth_token=gateway_secret, api_url=endpoint)

    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        env_url = os.environ.get("ANTHROPIC_BASE_URL", "").strip() or None
        return AnthropicRuntimeCredentials(api_key=env_key, api_url=env_url)

    raise CredentialNotFoundError(f"No Anthropic API key configured for tenant {tenant_id}")


def _get_provider_api_key(tenant_id: str) -> str | None:
    credentials = _get_provider_credentials(
        tenant_id=tenant_id,
        provider=ANTHROPIC_PROVIDER_KEY,
        model="",
    )
    if credentials:
        return _non_empty_string(credentials.get("anthropic_api_key"))
    return None


def _get_provider_credentials(*, tenant_id: str, provider: str, model: str) -> Mapping[str, Any] | None:
    configurations = _build_provider_manager(tenant_id).get_configurations(tenant_id)
    anthropic_config = configurations.get(provider) or configurations.get(ANTHROPIC_PROVIDER_KEY)
    if anthropic_config is None:
        return None

    model_credentials = _get_current_model_credentials(anthropic_config, model)
    if model_credentials:
        return model_credentials

    for credentials in _credential_candidates(anthropic_config):
        if _non_empty_string(credentials.get("anthropic_api_key")):
            return credentials
    return None


def _build_provider_manager(tenant_id: str) -> Any:
    manager_cls: Any = ProviderManager
    if not _provider_manager_requires_runtime():
        return manager_cls()

    model_assembly = create_plugin_model_assembly(tenant_id=tenant_id)
    return manager_cls(model_runtime=model_assembly.model_runtime)


def _get_current_model_credentials(provider_config: Any, model: str) -> Mapping[str, Any] | None:
    if not model:
        return None

    get_provider_model = getattr(provider_config, "get_provider_model", None)
    if callable(get_provider_model):
        provider_model = get_provider_model(model_type=ModelType.LLM, model=model)
        if provider_model is None:
            raise CredentialNotFoundError(f"Anthropic model {model} is not configured")
        raise_for_status = getattr(provider_model, "raise_for_status", None)
        if callable(raise_for_status):
            raise_for_status()

    get_current_credentials = getattr(provider_config, "get_current_credentials", None)
    if not callable(get_current_credentials):
        return None

    credentials = get_current_credentials(model_type=ModelType.LLM, model=model)
    if isinstance(credentials, Mapping):
        return credentials
    return None


def _non_empty_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _first_non_empty(credentials: Mapping[str, Any], keys: tuple[str, ...]) -> str | None:
    """Return the first non-empty string value among ``keys`` (alias fallback)."""
    for key in keys:
        value = _non_empty_string(credentials.get(key))
        if value:
            return value
    return None


def _provider_manager_requires_runtime() -> bool:
    signature = inspect.signature(ProviderManager)
    return any(
        parameter.default is inspect.Parameter.empty
        and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        for parameter in signature.parameters.values()
    )


def _credential_candidates(provider_config: Any) -> list[Mapping[str, Any]]:
    credentials = getattr(provider_config, "credentials", None)
    if isinstance(credentials, Mapping):
        return [credentials]

    custom_configuration = getattr(provider_config, "custom_configuration", None)
    custom_provider = getattr(custom_configuration, "provider", None)
    custom_credentials = getattr(custom_provider, "credentials", None)
    if isinstance(custom_credentials, Mapping):
        return [custom_credentials]

    return []

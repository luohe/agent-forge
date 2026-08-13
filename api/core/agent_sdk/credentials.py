from __future__ import annotations

import inspect
import os
from collections.abc import Mapping
from typing import Any, Final

from core.agent_sdk.exceptions import CredentialNotFoundError
from core.plugin.impl.model_runtime_factory import create_plugin_model_assembly
from core.provider_manager import ProviderManager

ANTHROPIC_PROVIDER_KEY: Final[str] = "langgenius/anthropic/anthropic"


def get_anthropic_api_key(tenant_id: str) -> str:
    provider_key = _get_provider_api_key(tenant_id)
    if provider_key:
        return provider_key

    env_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if env_key:
        return env_key

    raise CredentialNotFoundError(f"No Anthropic API key configured for tenant {tenant_id}")


def _get_provider_api_key(tenant_id: str) -> str | None:
    configurations = _build_provider_manager(tenant_id).get_configurations(tenant_id)
    anthropic_config = configurations.get(ANTHROPIC_PROVIDER_KEY)
    if anthropic_config is None:
        return None

    for credentials in _credential_candidates(anthropic_config):
        api_key = credentials.get("anthropic_api_key")
        if isinstance(api_key, str) and api_key.strip():
            return api_key.strip()
    return None


def _build_provider_manager(tenant_id: str) -> Any:
    manager_cls: Any = ProviderManager
    if not _provider_manager_requires_runtime():
        return manager_cls()

    model_assembly = create_plugin_model_assembly(tenant_id=tenant_id)
    return manager_cls(model_runtime=model_assembly.model_runtime)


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

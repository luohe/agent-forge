from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.agent_sdk.application.contracts import TrustedSessionContext
from core.agent_sdk.credentials import ANTHROPIC_PROVIDER_KEY
from core.plugin.impl.model_runtime_factory import create_plugin_model_assembly
from core.provider_manager import ProviderManager
from graphon.model_runtime.entities.model_entities import ModelType

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RuntimeCredentials:
    api_key: str
    base_url: str | None = None


class ProviderCredentialUnavailable(RuntimeError):  # noqa: N818 - contract name
    """The trusted tenant has no usable Anthropic provider credential."""


class DifyCredentialResolver:
    """Resolve Anthropic credentials only from the trusted context's tenant."""

    def __init__(
        self,
        provider_manager_factory: Callable[[str], Any] | None = None,
        *,
        scope_validator: Callable[[TrustedSessionContext], None],
        model: str = "",
        operation_timeout: float = 10,
    ) -> None:
        self._provider_manager_factory = provider_manager_factory or _build_provider_manager
        self._scope_validator = scope_validator
        self._model = model
        self._operation_timeout = operation_timeout

    async def resolve(self, context: TrustedSessionContext) -> RuntimeCredentials:
        self._scope_validator(context)

        def resolve_sync() -> RuntimeCredentials:
            manager = self._provider_manager_factory(context.tenant_id)
            configurations = manager.get_configurations(context.tenant_id)
            provider = configurations.get(ANTHROPIC_PROVIDER_KEY) or configurations.get("anthropic")
            credentials = _provider_credentials(provider, self._model)
            api_key = _non_empty(credentials.get("anthropic_api_key"))
            if api_key is None:
                raise ProviderCredentialUnavailable("Anthropic provider credential is unavailable for tenant")
            return RuntimeCredentials(
                api_key=api_key,
                base_url=_non_empty(credentials.get("anthropic_api_url")),
            )

        try:
            result = await asyncio.wait_for(asyncio.to_thread(resolve_sync), timeout=self._operation_timeout)
        except TimeoutError as exc:
            raise ProviderCredentialUnavailable("Anthropic provider credential lookup timed out") from exc
        logger.debug("Resolved tenant Anthropic provider credential")
        return result


def _build_provider_manager(tenant_id: str) -> Any:
    assembly = create_plugin_model_assembly(tenant_id=tenant_id)
    return ProviderManager(model_runtime=assembly.model_runtime)


def _provider_credentials(provider: Any, model: str) -> Mapping[str, Any]:
    if provider is None:
        return {}
    get_current_credentials = getattr(provider, "get_current_credentials", None)
    if callable(get_current_credentials) and model:
        current = get_current_credentials(model_type=ModelType.LLM, model=model)
        if isinstance(current, Mapping):
            return current
    direct = getattr(provider, "credentials", None)
    if isinstance(direct, Mapping):
        return direct
    custom = getattr(getattr(getattr(provider, "custom_configuration", None), "provider", None), "credentials", None)
    return custom if isinstance(custom, Mapping) else {}


def _non_empty(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None

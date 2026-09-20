"""Application orchestration for one trusted model request."""

from __future__ import annotations

from typing import Any

from .contracts import (
    CredentialRepository,
    ModelAdapter,
    ModelResponse,
    PluginInvocationResolver,
    PluginModelAdapter,
    RuntimeIdentityResolver,
    RuntimeModelResolver,
)
from .errors import ModelProxyError, ProviderFailureError
from .provider_capabilities import provider_capability


class SendModelMessage:
    def __init__(
        self,
        *,
        identity_resolver: RuntimeIdentityResolver,
        model_resolver: RuntimeModelResolver,
        credential_repository: CredentialRepository,
        adapter: ModelAdapter,
        plugin_invocation_resolver: PluginInvocationResolver | None = None,
        plugin_adapter: PluginModelAdapter | None = None,
    ) -> None:
        self._identity_resolver = identity_resolver
        self._model_resolver = model_resolver
        self._credential_repository = credential_repository
        self._adapter = adapter
        self._plugin_invocation_resolver = plugin_invocation_resolver
        self._plugin_adapter = plugin_adapter

    async def execute(self, *, source_ip: str, payload: dict[str, Any]) -> ModelResponse:
        try:
            physical = await self._identity_resolver.resolve(source_ip)
            runtime = await self._model_resolver.resolve(physical)
            if provider_capability(runtime.provider) is not None:
                credential = await self._credential_repository.resolve(runtime)
                return await self._adapter.messages(runtime=runtime, credential=credential, payload=payload)
            if self._plugin_invocation_resolver is None or self._plugin_adapter is None:
                from .errors import ProviderUnsupportedError

                raise ProviderUnsupportedError(runtime.provider)
            invocation = await self._plugin_invocation_resolver.resolve(runtime)
            return await self._plugin_adapter.messages(runtime=runtime, invocation=invocation, payload=payload)
        except ModelProxyError:
            raise
        except Exception as error:
            raise ProviderFailureError("model proxy infrastructure failed") from error

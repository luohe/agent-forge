"""Application orchestration for one trusted model request."""

from __future__ import annotations

from typing import Any

from .contracts import (
    CredentialRepository,
    ModelAdapter,
    ModelResponse,
    RuntimeIdentityResolver,
    RuntimeModelResolver,
)
from .errors import ModelProxyError, ProviderFailureError, ProviderUnsupportedError
from .provider_capabilities import uses_litellm


class SendModelMessage:
    def __init__(
        self,
        *,
        identity_resolver: RuntimeIdentityResolver,
        model_resolver: RuntimeModelResolver,
        credential_repository: CredentialRepository,
        adapter: ModelAdapter,
    ) -> None:
        self._identity_resolver = identity_resolver
        self._model_resolver = model_resolver
        self._credential_repository = credential_repository
        self._adapter = adapter

    async def execute(self, *, source_ip: str, payload: dict[str, Any]) -> ModelResponse:
        try:
            physical = await self._identity_resolver.resolve(source_ip)
            runtime = await self._model_resolver.resolve(physical)
            if not uses_litellm(runtime.provider):
                raise ProviderUnsupportedError(runtime.provider)
            credential = await self._credential_repository.resolve(runtime)
            return await self._adapter.messages(runtime=runtime, credential=credential, payload=payload)
        except ModelProxyError:
            raise
        except Exception as error:
            raise ProviderFailureError("model proxy infrastructure failed") from error

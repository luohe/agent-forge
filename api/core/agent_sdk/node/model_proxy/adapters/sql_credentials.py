"""SQLAlchemy credential repository with exact tenant/provider/reference matching."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.node.model_proxy.contracts import ProviderCredential, RuntimeModel
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, UnsafeEndpointError
from core.agent_sdk.node.model_proxy.provider_capabilities import CredentialScope
from core.helper import encrypter
from core.helper.ssrf_proxy import validate_outbound_url
from core.tools.errors import ToolSSRFError
from graphon.model_runtime.entities.model_entities import ModelType
from models.provider import ProviderCredential as ProviderCredentialRecord
from models.provider import ProviderModelCredential

from .provider_credentials import BUILTIN_ANTHROPIC_PROVIDER, ProviderCredentialAdapterRegistry

__all__ = ["BUILTIN_ANTHROPIC_PROVIDER", "SqlCredentialRepository"]

_PROVIDER_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})


class SqlCredentialRepository:
    """Decrypt only fields owned by the exact provider schema; never scan or fall back."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], AbstractContextManager[Session]],
        registry: ProviderCredentialAdapterRegistry | None = None,
        max_concurrency: int = 16,
    ) -> None:
        self._session_factory = session_factory
        self._registry = registry or ProviderCredentialAdapterRegistry()
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def resolve(self, runtime: RuntimeModel) -> ProviderCredential:
        async with self._semaphore:
            return await asyncio.to_thread(self._resolve_sync, runtime)

    def _resolve_sync(self, runtime: RuntimeModel) -> ProviderCredential:
        provider_adapter = self._registry.get(runtime.provider)
        aliases = provider_adapter.aliases
        with self._session_factory() as session:
            if (
                runtime.credential_type in _PROVIDER_TYPES
                and CredentialScope.PROVIDER in provider_adapter.credential_scopes
            ):
                statement = select(ProviderCredentialRecord.encrypted_config).where(
                    ProviderCredentialRecord.id == runtime.credential_ref,
                    ProviderCredentialRecord.tenant_id == runtime.tenant_id,
                    ProviderCredentialRecord.provider_name.in_(aliases),
                )
            elif (
                runtime.credential_type in _MODEL_TYPES and CredentialScope.MODEL in provider_adapter.credential_scopes
            ):
                statement = select(ProviderModelCredential.encrypted_config).where(
                    ProviderModelCredential.id == runtime.credential_ref,
                    ProviderModelCredential.tenant_id == runtime.tenant_id,
                    ProviderModelCredential.provider_name.in_(aliases),
                    ProviderModelCredential.model_name == runtime.model,
                    ProviderModelCredential.model_type == ModelType.LLM,
                )
            else:
                raise CredentialUnavailableError("unsupported credential_ref type")
            encrypted = session.scalar(statement)
        if not encrypted:
            raise CredentialUnavailableError("credential reference does not exist for tenant/provider")
        try:
            values = json.loads(encrypted) if isinstance(encrypted, str) else encrypted
        except (TypeError, json.JSONDecodeError) as error:
            raise CredentialUnavailableError("credential payload is invalid") from error
        if not isinstance(values, dict):
            raise CredentialUnavailableError("credential payload must be an object")
        credential = provider_adapter.adapt(runtime.tenant_id, values, encrypter.decrypt_token)
        if credential.api_base is not None:
            try:
                validate_outbound_url(credential.api_base)
            except ToolSSRFError as error:
                raise UnsafeEndpointError("custom model endpoint is unsafe") from error
        return credential

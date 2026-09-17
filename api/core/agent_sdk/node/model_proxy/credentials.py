"""Exact tenant/provider/reference credential lookup for the P0 Anthropic adapter."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.helper import encrypter
from graphon.model_runtime.entities.model_entities import ModelType
from models.provider import ProviderCredential, ProviderModelCredential

from .contracts import AnthropicCredential, RuntimeModel
from .errors import CredentialUnavailableError, ProviderUnsupportedError

ANTHROPIC_PROVIDER = "langgenius/anthropic/anthropic"
_ANTHROPIC_PROVIDER_ALIASES = frozenset(
    {ANTHROPIC_PROVIDER, "anthropic", "langgenius/anthropic", "langgenius/anthropic/anthropic:latest"}
)
_PROVIDER_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})


class SqlCredentialRepository:
    """Decrypt only the declared official field; never scan, cache, or fall back."""

    def __init__(
        self, *, session_factory: Callable[[], AbstractContextManager[Session]], max_concurrency: int = 16
    ) -> None:
        self._session_factory = session_factory
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def resolve(self, runtime: RuntimeModel) -> AnthropicCredential:
        async with self._semaphore:
            return await asyncio.to_thread(self._resolve_sync, runtime)

    def _resolve_sync(self, runtime: RuntimeModel) -> AnthropicCredential:
        if runtime.provider not in _ANTHROPIC_PROVIDER_ALIASES:
            raise ProviderUnsupportedError(runtime.provider)
        with self._session_factory() as session:
            if runtime.credential_type in _PROVIDER_TYPES:
                statement = select(ProviderCredential.encrypted_config).where(
                    ProviderCredential.id == runtime.credential_ref,
                    ProviderCredential.tenant_id == runtime.tenant_id,
                    ProviderCredential.provider_name.in_(_ANTHROPIC_PROVIDER_ALIASES),
                )
            elif runtime.credential_type in _MODEL_TYPES:
                statement = select(ProviderModelCredential.encrypted_config).where(
                    ProviderModelCredential.id == runtime.credential_ref,
                    ProviderModelCredential.tenant_id == runtime.tenant_id,
                    ProviderModelCredential.provider_name.in_(_ANTHROPIC_PROVIDER_ALIASES),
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
        encrypted_api_key = values.get("anthropic_api_key")
        if not isinstance(encrypted_api_key, str) or not encrypted_api_key:
            raise CredentialUnavailableError("anthropic_api_key is missing")
        try:
            api_key = encrypter.decrypt_token(runtime.tenant_id, encrypted_api_key)
        except Exception as error:
            raise CredentialUnavailableError("anthropic_api_key cannot be decrypted") from error
        if not isinstance(api_key, str) or not api_key.strip():
            raise CredentialUnavailableError("anthropic_api_key is missing")
        return AnthropicCredential(
            api_key=api_key.strip(),
            api_base=_validated_api_base(values.get("anthropic_api_url")),
        )


def _validated_api_base(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CredentialUnavailableError("anthropic_api_url is invalid")
    normalized = value.strip().rstrip("/")
    parsed = urlsplit(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise CredentialUnavailableError("anthropic_api_url is invalid")
    try:
        _ = parsed.port
    except ValueError as error:
        raise CredentialUnavailableError("anthropic_api_url is invalid") from error
    return normalized

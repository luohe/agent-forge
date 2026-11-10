"""Framework-neutral contracts for the Agent Node model-proxy use case."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole


@dataclass(frozen=True, slots=True)
class RuntimePhysicalIdentity:
    node_id: str
    app_id: str
    runtime_role: RuntimeRole
    instance_id: str
    generation: int


@dataclass(frozen=True, slots=True)
class RuntimeModel:
    tenant_id: str
    app_id: str
    agent_id: str
    runtime_role: RuntimeRole
    instance_id: str
    generation: int
    snapshot_id: str
    snapshot_fingerprint: str
    provider: str
    model: str
    credential_type: str
    credential_ref: str


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    """Model credential translated into LiteLLM provider, base URL, and extra headers.

    ``extra_headers`` carries per-config custom headers (e.g. gateway auth codes like
    Aihubmix's APP-Code)。兼容期旧 aihubmix 凭据该字段为 None。
    """

    api_key: str | None
    litellm_provider: str = "anthropic"
    api_base: str | None = None
    extra_headers: dict[str, str] | None = None


class RuntimeIdentityResolver(Protocol):
    async def resolve(self, source_ip: str) -> RuntimePhysicalIdentity: ...


class RuntimeModelResolver(Protocol):
    async def resolve(self, identity: RuntimePhysicalIdentity) -> RuntimeModel: ...


class CredentialRepository(Protocol):
    async def resolve(self, runtime: RuntimeModel) -> ProviderCredential: ...


class ModelResponse(Protocol):
    content_type: str
    streaming: bool

    async def json_body(self) -> dict[str, Any]: ...
    def iter_sse(self) -> AsyncIterator[bytes]: ...
    async def close(self) -> None: ...


class ModelAdapter(Protocol):
    async def messages(
        self, *, runtime: RuntimeModel, credential: ProviderCredential, payload: dict[str, Any]
    ) -> ModelResponse: ...

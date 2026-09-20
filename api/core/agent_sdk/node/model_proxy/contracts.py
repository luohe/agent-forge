"""Framework-neutral contracts for the Agent Node model-proxy use case."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from graphon.model_runtime.entities.model_entities import ModelFeature
from graphon.model_runtime.protocols.runtime import ModelRuntime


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
    plugin_id: str = ""


class ProviderRoute(StrEnum):
    ANTHROPIC_MESSAGES = "anthropic_messages"
    CHAT_COMPLETIONS = "chat_completions"
    RESPONSES = "responses"


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    """Trusted LiteLLM route produced from one exact provider schema."""

    api_key: str | None
    litellm_provider: str = "anthropic"
    api_base: str | None = None
    provider_options: Mapping[str, Any] = field(default_factory=dict)
    route: ProviderRoute = ProviderRoute.ANTHROPIC_MESSAGES


class RuntimeIdentityResolver(Protocol):
    async def resolve(self, source_ip: str) -> RuntimePhysicalIdentity: ...


class RuntimeModelResolver(Protocol):
    async def resolve(self, identity: RuntimePhysicalIdentity) -> RuntimeModel: ...


class CredentialRepository(Protocol):
    async def resolve(self, runtime: RuntimeModel) -> ProviderCredential: ...


@dataclass(frozen=True, slots=True)
class PluginInvocation:
    runtime: ModelRuntime
    credentials: dict[str, Any]
    features: frozenset[ModelFeature]


class PluginInvocationResolver(Protocol):
    async def resolve(self, runtime: RuntimeModel) -> PluginInvocation: ...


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


class PluginModelAdapter(Protocol):
    async def messages(
        self, *, runtime: RuntimeModel, invocation: PluginInvocation, payload: dict[str, Any]
    ) -> ModelResponse: ...

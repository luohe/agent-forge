"""Immutable contracts for the Agent Node-local model proxy."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol


class RuntimeRole(StrEnum):
    PREVIEW = "preview"
    PUBLISHED = "published"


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
class AnthropicCredential:
    api_key: str
    api_base: str | None = None


class RuntimeIdentityResolver(Protocol):
    async def resolve(self, source_ip: str) -> RuntimePhysicalIdentity: ...


class RuntimeModelResolver(Protocol):
    async def resolve(self, identity: RuntimePhysicalIdentity) -> RuntimeModel: ...


class CredentialRepository(Protocol):
    async def resolve(self, runtime: RuntimeModel) -> AnthropicCredential: ...


class ModelResponse(Protocol):
    content_type: str
    streaming: bool

    async def json_body(self) -> dict[str, Any]: ...
    def iter_sse(self) -> AsyncIterator[bytes]: ...
    async def close(self) -> None: ...


class ModelAdapter(Protocol):
    async def messages(
        self, *, runtime: RuntimeModel, credential: AnthropicCredential, payload: dict[str, Any]
    ) -> ModelResponse: ...

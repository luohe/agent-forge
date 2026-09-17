"""Immutable contracts owned by the Agent Model Gateway policy core."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

_MAX_ID_LENGTH = 255
_MAX_REFERENCE_LENGTH = 512


def _normalized_non_empty(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("value must not be blank")
    return normalized


IdentityString = Annotated[str, Field(max_length=_MAX_ID_LENGTH), AfterValidator(_normalized_non_empty)]
ReferenceString = Annotated[str, Field(max_length=_MAX_REFERENCE_LENGTH), AfterValidator(_normalized_non_empty)]


class RuntimeType(StrEnum):
    """Agent runtime protocol families understood by gateway policy."""

    CLAUDE = "claude"
    CODEX = "codex"


class RuntimeRole(StrEnum):
    """Configuration authority used by an Agent runtime."""

    PREVIEW = "preview"
    PUBLISHED = "published"


class CompatibilityLevel(StrEnum):
    """Verified support level for a logical model and runtime pair."""

    FULL = "FULL"
    STANDARD = "STANDARD"
    BASIC = "BASIC"
    UNSUPPORTED = "UNSUPPORTED"


class RuntimeModelIdentity(BaseModel):
    """Trusted owner chain and model ACL embedded in a runtime token."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: IdentityString
    app_id: IdentityString
    agent_id: IdentityString
    runtime_type: RuntimeType
    runtime_role: RuntimeRole
    instance_id: IdentityString
    generation: int = Field(ge=0)
    logical_models: tuple[IdentityString, ...]
    policy_version: int = Field(ge=0)
    config_source_id: ReferenceString
    config_fingerprint: ReferenceString

    @field_validator("logical_models")
    @classmethod
    def validate_logical_models(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """Reject an empty ACL and duplicates after identifier normalization."""
        if not value:
            raise ValueError("logical_models must contain at least one model")
        if len(set(value)) != len(value):
            raise ValueError("logical_models must not contain duplicates")
        return value


class RuntimeTokenClaims(BaseModel):
    """Verified token result with normalized timestamps."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    identity: RuntimeModelIdentity
    jti: IdentityString
    issued_at: datetime
    not_before: datetime
    expires_at: datetime


class AuditContext(BaseModel):
    """Stable trusted dimensions emitted by authorization without token disclosure."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: IdentityString
    app_id: IdentityString
    agent_id: IdentityString
    runtime_type: RuntimeType
    runtime_role: RuntimeRole
    instance_id: IdentityString
    generation: int = Field(ge=0)
    policy_version: int = Field(ge=0)
    logical_model: IdentityString
    token_jti_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class ModelAuthorization(BaseModel):
    """Authorization result passed to model-resolution policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    identity: RuntimeModelIdentity
    logical_model: IdentityString
    audit_context: AuditContext


class CompatibilityResult(BaseModel):
    """Verified compatibility evidence for one runtime family."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    runtime_type: RuntimeType
    level: CompatibilityLevel
    verified_runtime_version: ReferenceString | None = None
    verified_gateway_version: ReferenceString | None = None
    verified_at: datetime | None = None


class LogicalModel(BaseModel):
    """Stable model identifier and policy metadata, independent of a provider deployment."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: IdentityString
    tenant_id: IdentityString | None = None
    display_name: IdentityString
    enabled: bool
    runtime_types: tuple[RuntimeType, ...]
    compatibility: tuple[CompatibilityResult, ...]
    deployment_policy_ref: ReferenceString

    @field_validator("runtime_types")
    @classmethod
    def validate_runtime_types(cls, value: tuple[RuntimeType, ...]) -> tuple[RuntimeType, ...]:
        if not value:
            raise ValueError("runtime_types must not be empty")
        if len(set(value)) != len(value):
            raise ValueError("runtime_types must not contain duplicates")
        return value

    @field_validator("compatibility")
    @classmethod
    def validate_compatibility(cls, value: tuple[CompatibilityResult, ...]) -> tuple[CompatibilityResult, ...]:
        runtime_types = [result.runtime_type for result in value]
        if len(set(runtime_types)) != len(runtime_types):
            raise ValueError("compatibility must not contain duplicate runtime types")
        return value


class LogicalModelResolution(BaseModel):
    """Provider-neutral output of logical model resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    logical_model_id: IdentityString
    deployment_policy_ref: ReferenceString
    compatibility: CompatibilityResult
    audit_context: AuditContext


class ContentSafetyStage(StrEnum):
    """Neutral content boundaries where a safety policy may run."""

    INPUT = "input"
    OUTPUT = "output"
    TOOL_INPUT = "tool_input"
    TOOL_OUTPUT = "tool_output"


class ContentSafetyDecision(BaseModel):
    """Vendor-neutral result returned by a content-safety port."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: Literal["allow", "block", "redact", "replace"]
    content: str | None = None
    reason: str | None = None
    rule_id: str | None = None
    audit_id: str | None = None


ContentSafetyContext = dict[str, Any]

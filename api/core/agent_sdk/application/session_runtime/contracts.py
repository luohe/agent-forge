"""Backend-neutral contracts for the shared Agent Session Runtime boundary."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class RuntimeRole(StrEnum):
    PREVIEW = "preview"
    PUBLISHED = "published"


class RuntimePrincipal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str
    actor_type: Literal["account", "end_user", "service_end_user"]
    actor_id: str
    authenticated_app_id: str | None = None


class RuntimeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    principal: RuntimePrincipal
    role: RuntimeRole
    requested_agent_id: str | None = None


class ConfigIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: RuntimeRole
    source_kind: Literal["active_snapshot", "frozen_snapshot", "draft"]
    source_id: str
    version: str
    fingerprint: str
    transitional: bool = False


class ResolvedRuntimeIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str
    app_id: str
    agent_id: str
    config_identity: ConfigIdentity


class AttachmentRef(BaseModel):
    """Legacy internal reference retained only for source compatibility."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["workspace_file", "upload_file", "remote_url"]
    reference: str
    name: str | None = None
    media_type: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class RuntimeInput(BaseModel):
    """Untrusted public message input accepted by Preview and Published surfaces."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_message_id: str
    text: str = ""
    # Optional caller-owned identity for stateful Dify tool executors. It is
    # deliberately separate from the platform/Claude session id.
    session_key: str | None = None
    upload_ids: list[str] = Field(default_factory=list)
    attachments: list[AttachmentRef] = Field(default_factory=list, exclude=True)
    metadata: dict[str, Any] = Field(default_factory=dict, exclude=True)
    response_mode: Literal["streaming", "blocking"] = "streaming"
    ephemeral: bool = False
    # Standing trigger prompt for this fire. None leaves the stored instruction
    # unchanged. "" deletes it. A non-empty value replaces it for the next CLI open.
    trigger_instruction: str | None = None
    actor_type: Literal["account", "end_user", "service_end_user"] | None = None
    actor_id: str | None = None


class RuntimeEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal[
        "accepted",
        "committed",
        "text",
        "thinking",
        "tool",
        "system",
        "terminal",
        "interaction_required",
        "interaction_resolved",
        "runtime_state",
    ]
    session_id: str
    sdk_session_id: str | None = None
    run_id: str | None = None
    sequence: int = 0
    event_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class RuntimeStreamItem(BaseModel):
    """One logical event or transport heartbeat from a runtime subscription."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["event", "heartbeat"]
    event: RuntimeEvent | None = None
    data: str | None = None

    @classmethod
    def runtime_event(cls, event: RuntimeEvent) -> RuntimeStreamItem:
        return cls(kind="event", event=event)

    @classmethod
    def heartbeat(cls, data: str) -> RuntimeStreamItem:
        return cls(kind="heartbeat", data=data)


class StopTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    run_id: str | None = None


class OwnedSession(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str


class SessionSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    config_identity: ConfigIdentity
    title: str | None = None
    status: str = "active"


class SessionDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    session_id: str
    instance_status: str
    messages: list[dict[str, Any]] = Field(default_factory=list)
    config_identity: ConfigIdentity


class CommandAck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    accepted: bool
    session_id: str
    client_message_id: str
    run_id: str | None = None


class RuntimeInstanceKey(BaseModel):
    """Stable identity of one independently provisioned App runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    app_id: str
    role: RuntimeRole = RuntimeRole.PREVIEW


class InstanceBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instance_id: str
    app_id: str
    tenant_id: str
    role: RuntimeRole = RuntimeRole.PREVIEW
    node_id: str
    status: str
    generation: int
    applied_config_source_kind: str | None = None
    applied_config_source_id: str | None = None
    applied_config_fingerprint: str | None = None
    local_data_path: str | None = None
    fault_code: str | None = None

    @property
    def key(self) -> RuntimeInstanceKey:
        return RuntimeInstanceKey(app_id=self.app_id, role=self.role)

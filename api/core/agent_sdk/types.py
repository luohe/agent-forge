from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TokenUsage(BaseModel):
    """Aggregated token consumption for a single SDK execution."""

    model_config = ConfigDict(extra="forbid")

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0

    @model_validator(mode="after")
    def fill_total_tokens(self) -> TokenUsage:
        if self.total_tokens == 0 and (self.input_tokens or self.output_tokens):
            self.total_tokens = self.input_tokens + self.output_tokens
        return self


class SdkExecutionConfig(BaseModel):
    """Configuration consumed by the Claude Agent SDK runtime for one execution.

    The ``api_key`` lives only in the in-memory execution config; persistence
    layers (``AgentSoulSdkConfig``) and ``TaskPayload`` MUST NOT carry it.
    """

    model_config = ConfigDict(extra="forbid")

    model: str
    system_prompt: str = ""
    max_turns: int = 200
    max_budget_tokens: int | None = None
    effort: Literal["low", "medium", "high"] = "high"
    permission_mode: Literal["default", "plan", "acceptEdits"] = "default"
    allowed_tools: list[str] = Field(default_factory=list)
    disallowed_tools: list[str] = Field(default_factory=list)
    api_key: str
    api_url: str | None = None
    idle_timeout_seconds: int = 300
    process_exit_timeout_seconds: float = 10


class AgentEvent(BaseModel):
    """Raw event emitted by the Agent SDK stream."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["assistant_message", "tool_use", "tool_result", "thinking", "error", "session_end"]
    data: dict[str, Any] = Field(default_factory=dict)


class TranslatedEvent(BaseModel):
    """Dify-side event shape translated from :class:`AgentEvent`."""

    model_config = ConfigDict(extra="forbid")

    event: Literal["message", "tool_call", "tool_result", "reasoning_chunk", "error", "message_end"]
    data: dict[str, Any] = Field(default_factory=dict)


class TaskPayload(BaseModel):
    """Enqueued task payload for asynchronous Agent SDK execution.

    ``extra="forbid"`` guards against accidentally leaking ``api_key`` or other
    secrets through the queue. Credentials are resolved at runtime from the
    tenant-scoped credential store, never embedded in the payload.
    """

    model_config = ConfigDict(extra="forbid")

    task_id: str
    app_id: str
    agent_id: str
    config_snapshot_id: str
    conversation_id: str
    message_id: str
    query: str
    resume_session_id: str | None = None
    tenant_id: str
    user_id: str
    user_type: Literal["account", "end_user"]
    invoke_from: Literal["web_app", "service_api"]
    created_at: int

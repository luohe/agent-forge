"""Pydantic v2 inbound models for the Anthropic Messages-compatible surface."""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)


class StrictProtocolModel(BaseModel):
    """Reject misspelled protocol fields instead of silently forwarding them."""

    model_config = ConfigDict(extra="forbid")


class CacheControl(StrictProtocolModel):
    type: Literal["ephemeral"]
    ttl: Literal["5m", "1h"] | None = None


class TextBlock(StrictProtocolModel):
    type: Literal["text"]
    text: str
    cache_control: CacheControl | None = None


class ToolUseBlock(StrictProtocolModel):
    type: Literal["tool_use"]
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    input: JsonValue
    cache_control: CacheControl | None = None


class ToolResultBlock(StrictProtocolModel):
    type: Literal["tool_result"]
    tool_use_id: str = Field(min_length=1)
    content: str | list[TextBlock]
    is_error: StrictBool | None = None
    cache_control: CacheControl | None = None


class UnsupportedContentBlock(StrictProtocolModel):
    """Recognize multimodal blocks so the capability boundary can reject them stably."""

    type: Literal["image", "document"]
    source: dict[str, JsonValue]
    cache_control: CacheControl | None = None


ContentBlock = Annotated[
    TextBlock | ToolUseBlock | ToolResultBlock | UnsupportedContentBlock,
    Field(discriminator="type"),
]


class Message(StrictProtocolModel):
    role: Literal["user", "assistant"]
    content: str | list[ContentBlock]

    @model_validator(mode="after")
    def validate_block_roles(self) -> Message:
        if isinstance(self.content, str):
            return self
        for block in self.content:
            if isinstance(block, ToolUseBlock) and self.role != "assistant":
                raise ValueError("tool_use blocks require assistant role")
            if isinstance(block, ToolResultBlock) and self.role != "user":
                raise ValueError("tool_result blocks require user role")
        return self


class ToolDefinition(StrictProtocolModel):
    """Client and Anthropic-hosted tool declarations accepted by Messages."""

    name: str
    description: str | None = None
    input_schema: dict[str, JsonValue] | None = None
    input_examples: list[dict[str, JsonValue]] | None = None
    cache_control: CacheControl | None = None
    type: str | None = None
    max_uses: StrictInt | None = None
    allowed_callers: list[str] | None = None
    allowed_domains: list[str] | None = None
    blocked_domains: list[str] | None = None
    user_location: dict[str, JsonValue] | None = None


class ToolChoice(StrictProtocolModel):
    type: Literal["auto", "any", "tool", "none"]
    name: str | None = None
    disable_parallel_tool_use: StrictBool | None = None


class ThinkingConfig(StrictProtocolModel):
    type: Literal["enabled", "disabled", "adaptive"]
    budget_tokens: StrictInt | None = Field(default=None, gt=0)


class Metadata(StrictProtocolModel):
    user_id: str | None = None


class ContextManagementEdit(StrictProtocolModel):
    type: str
    trigger: JsonValue | None = None
    keep: JsonValue | None = None
    clear_at_least: JsonValue | None = None
    exclude_tools: list[str] | None = None


class ContextManagement(StrictProtocolModel):
    edits: list[ContextManagementEdit]


class OutputConfig(StrictProtocolModel):
    effort: Literal["low", "medium", "high", "max"] | None = None
    format: dict[str, JsonValue] | None = None


class MessagesRequest(StrictProtocolModel):
    """Validate the supported Anthropic Messages request contract."""

    _SERVER_OWNED: ClassVar[frozenset[str]] = frozenset(
        {"api_key", "api_base", "base_url", "custom_llm_provider", "organization", "api_version", "client"}
    )

    @model_validator(mode="before")
    @classmethod
    def reject_server_owned_fields(cls, value: Any) -> Any:
        if isinstance(value, dict) and cls._SERVER_OWNED.intersection(value):
            raise ValueError("request contains server-owned routing fields")
        return value

    model: str | None = None
    messages: list[Message] = Field(max_length=1000)
    max_tokens: StrictInt = Field(gt=0)
    stream: StrictBool = False
    system: str | list[TextBlock] | None = None
    tools: list[ToolDefinition] | None = Field(default=None, max_length=256)
    tool_choice: ToolChoice | None = None
    thinking: ThinkingConfig | None = None
    metadata: Metadata | None = None
    stop_sequences: list[str] | None = Field(default=None, max_length=100)
    temperature: StrictFloat | StrictInt | None = Field(default=None, ge=0, le=1)
    top_k: StrictInt | None = Field(default=None, gt=0)
    top_p: StrictFloat | StrictInt | None = Field(default=None, gt=0, le=1)
    context_management: ContextManagement | None = None
    output_config: OutputConfig | None = None
    service_tier: Literal["auto", "standard_only"] | None = None

    @field_validator("model")
    @classmethod
    def validate_model(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("model must not be blank")
        return value

    @field_validator("stop_sequences")
    @classmethod
    def validate_stop_sequences(cls, value: list[str] | None) -> list[str] | None:
        if value is not None and any(not item or len(item) > 1024 for item in value):
            raise ValueError("stop sequences must contain 1-1024 characters")
        return value

    def has_unsupported_multimodal_content(self) -> bool:
        return any(
            isinstance(block, UnsupportedContentBlock)
            for message in self.messages
            if isinstance(message.content, list)
            for block in message.content
        )

    def passthrough_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude_none=True)

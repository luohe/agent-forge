"""Thin inbound check for the Anthropic Messages surface.

Protocol shape belongs to LiteLLM. This model only keeps the envelope the node
must own: a message list, a positive token limit, and no client-supplied routing.
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictInt, model_validator


class MessagesRequest(BaseModel):
    """Accept an Anthropic Messages body and refuse server-owned routing fields."""

    model_config = ConfigDict(extra="allow")

    _SERVER_OWNED: ClassVar[frozenset[str]] = frozenset(
        {
            "api_key",
            "api_base",
            "base_url",
            "custom_llm_provider",
            "organization",
            "api_version",
            "client",
            "extra_headers",
        }
    )

    @model_validator(mode="before")
    @classmethod
    def reject_server_owned_fields(cls, value: Any) -> Any:
        if isinstance(value, dict) and cls._SERVER_OWNED.intersection(value):
            raise ValueError("request contains server-owned routing fields")
        return value

    messages: list[JsonValue]
    max_tokens: StrictInt = Field(gt=0)

    def passthrough_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="python", exclude_none=True)

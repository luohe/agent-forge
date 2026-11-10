from __future__ import annotations

import re
from typing import Any

import pydantic

from graphon.model_runtime.entities.model_entities import ModelType

# ADR-3：provider 通用化为 litellm custom_llm_provider 白名单（litellm 1.89.3 通用子集）。
# 新增 provider 先验证 LiteLLMModelRuntime 协议映射，再扩此集合。
SUPPORTED_LITELLM_PROVIDERS: frozenset[str] = frozenset(
    {
        "openai",
        "anthropic",
        "gemini",
        "deepseek",
        "cohere",
        "mistral",
        "dashscope",
        "xai",
        "openrouter",
        "azure_ai",
        "lm_studio",
    }
)

_HTTP_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


def validate_litellm_provider(provider: str) -> None:
    if provider not in SUPPORTED_LITELLM_PROVIDERS:
        raise ValueError(f"litellm_provider '{provider}' not in supported whitelist")


def _strip_non_blank(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("must be non-blank")
    return value


def _validate_api_base(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not _HTTP_URL_RE.match(value):
        raise ValueError("api_base must be an http(s) URL")
    return value


def _validate_extra_headers(value: dict[str, str]) -> dict[str, str]:
    for key in value:
        if not key or not key.strip():
            raise ValueError("extra_headers keys must be non-blank")
    return value


class ModelConfigCreatePayload(pydantic.BaseModel):
    """创建配置条目（console 契约 §2）。secret 字段由 service 层加密后落库。"""

    name: str
    model_type: ModelType
    litellm_provider: str
    model: str
    api_base: str | None = None
    api_key: str
    extra_headers: dict[str, str] = pydantic.Field(default_factory=dict)
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None

    _name = pydantic.field_validator("name")(_strip_non_blank)
    _model = pydantic.field_validator("model")(_strip_non_blank)
    _provider = pydantic.field_validator("litellm_provider")(
        lambda v: (validate_litellm_provider(_strip_non_blank(v)), _strip_non_blank(v))[1]
    )
    _api_key = pydantic.field_validator("api_key")(_strip_non_blank)
    _api_base = pydantic.field_validator("api_base")(_validate_api_base)
    _headers = pydantic.field_validator("extra_headers")(_validate_extra_headers)


class ModelConfigUpdatePayload(pydantic.BaseModel):
    """更新配置条目（console 契约 §4）。secret 字段缺省 = 保留原值；extra_headers 按键合并（空串删除该键）。"""

    name: str | None = None
    model_type: ModelType | None = None
    litellm_provider: str | None = None
    model: str | None = None
    api_base: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, str] | None = None
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None
    is_active: bool | None = None

    _name = pydantic.field_validator("name")(lambda v: None if v is None else _strip_non_blank(v))
    _provider = pydantic.field_validator("litellm_provider")(
        lambda v: None if v is None else (validate_litellm_provider(_strip_non_blank(v)), _strip_non_blank(v))[1]
    )
    _api_key = pydantic.field_validator("api_key")(lambda v: None if v is None else _strip_non_blank(v))
    _api_base = pydantic.field_validator("api_base")(_validate_api_base)
    _headers = pydantic.field_validator("extra_headers")(lambda v: v if v is None else _validate_extra_headers(v))

    @pydantic.model_validator(mode="after")
    def _require_at_least_one_field(self) -> ModelConfigUpdatePayload:
        if all(getattr(self, f) is None for f in self.__class__.model_fields):
            raise ValueError("at least one field must be provided")
        return self

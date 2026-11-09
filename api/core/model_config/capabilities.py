from __future__ import annotations

import logging
from typing import Any

import litellm

from graphon.model_runtime.entities.common_entities import I18nObject
from graphon.model_runtime.entities.model_entities import (
    AIModelEntity,
    FetchFrom,
    ModelFeature,
    ModelPropertyKey,
    ModelType,
    ParameterRule,
)

logger = logging.getLogger(__name__)

_DEFAULT_CONTEXT_SIZE = 8192
_DEFAULT_MAX_OUTPUT_TOKENS = 4096
_DEFAULT_MAX_CHUNKS = 64

# model_info JSON 允许覆盖的键（其余键忽略，防止任意字段污染契约）
_OVERRIDABLE_KEYS = frozenset(
    {
        "max_input_tokens",
        "max_output_tokens",
        "supports_vision",
        "supports_function_calling",
        "supports_response_schema",
        "max_chunks",
    }
)


def _builtin_model_info(model: str, litellm_provider: str) -> dict[str, Any]:
    try:
        return dict(litellm.get_model_info(model=model, custom_llm_provider=litellm_provider) or {})
    except Exception:  # litellm 内置库未知模型：兜底保守默认（ADR-6）
        logger.info("model_info builtin lookup miss", extra={"model": model, "provider": litellm_provider})
        return {}


def _features_from(info: dict[str, Any]) -> list[ModelFeature]:
    features: list[ModelFeature] = []
    if info.get("supports_vision"):
        features.append(ModelFeature.VISION)
    if info.get("supports_function_calling"):
        features.extend([ModelFeature.TOOL_CALL, ModelFeature.STREAM_TOOL_CALL, ModelFeature.MULTI_TOOL_CALL])
    if info.get("supports_response_schema"):
        features.append(ModelFeature.STRUCTURED_OUTPUT)
    return features


def effective_model_schema(
    *, model: str, litellm_provider: str, model_type: ModelType, override: dict[str, Any] | None
) -> AIModelEntity:
    """能力兜底链（ADR-6）：配置覆盖 > litellm 内置库 > 保守默认，产出 graphon AIModelEntity。"""
    builtin = _builtin_model_info(model, litellm_provider)
    merged: dict[str, Any] = {key: builtin[key] for key in _OVERRIDABLE_KEYS if key in builtin}
    if override:
        merged.update({key: value for key, value in override.items() if key in _OVERRIDABLE_KEYS})

    properties: dict[ModelPropertyKey, Any] = {
        ModelPropertyKey.MODE: model_type.value,
        ModelPropertyKey.CONTEXT_SIZE: merged.get("max_input_tokens") or _DEFAULT_CONTEXT_SIZE,
    }
    if model_type == ModelType.TEXT_EMBEDDING:
        properties[ModelPropertyKey.MAX_CHUNKS] = merged.get("max_chunks") or _DEFAULT_MAX_CHUNKS

    parameter_rules = [
        ParameterRule(
            name="max_tokens",
            label=I18nObject(en_US="Max Tokens"),
            type="int",
            min=1,
            max=merged.get("max_output_tokens") or _DEFAULT_MAX_OUTPUT_TOKENS,
        )
    ]

    return AIModelEntity(
        model=model,
        label=I18nObject(en_US=model),
        model_type=model_type,
        features=_features_from(merged) or None,
        fetch_from=FetchFrom.CUSTOMIZABLE_MODEL,
        model_properties=properties,
        parameter_rules=parameter_rules,
    )

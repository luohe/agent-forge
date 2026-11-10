"""配置库条目的运行时解析实体与 ModelInstance 适配载体（ADR-5）。

`ModelConfigBundle` 是 `ProviderModelBundle` 的轻量替身：只暴露 `ModelInstance`
真正消费的最小接口（`configuration.provider.provider` / `configuration.tenant_id` /
`configuration.model_settings` / `configuration.using_provider_type` /
`configuration.get_current_credentials` + `model_type_instance`），不反向复用
`ProviderConfiguration` 的插件 schema 装配。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.model_providers.base.ai_model import AIModel
from models.provider import ProviderType


@dataclass(frozen=True, slots=True)
class ResolvedModelConfig:
    """解密后的配置条目（明文只存在于 console 进程内）。"""

    id: str
    name: str
    model_type: ModelType
    litellm_provider: str
    model: str
    api_key: str
    api_base: str | None = None
    extra_headers: dict[str, str] | None = None
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class _SimpleProvider:
    """`ProviderConfiguration.provider` 的最小替身（仅 `.provider` 被消费）。"""

    provider: str


@dataclass(frozen=True, slots=True)
class ModelConfigConfiguration:
    """`ProviderConfiguration` 的最小替身。

    配置库条目天然 CUSTOM 语义（不走 SYSTEM/托管 quota，ADR-1/范围外说明）；
    `model_settings` 恒 None → `ModelInstance._get_load_balancing_manager` 返回 None，
    兼容期不引入 LB。
    """

    tenant_id: str
    provider: _SimpleProvider
    using_provider_type: ProviderType = ProviderType.CUSTOM
    model_settings: None = None

    def get_current_credentials(self, *, model_type: ModelType, model: str) -> Mapping[str, Any] | None:
        return None


@dataclass(slots=True)
class ModelConfigBundle:
    """`ProviderModelBundle` 的轻量替身：ModelInstance 外观的供应侧。"""

    configuration: ModelConfigConfiguration
    model_type_instance: AIModel
    resolved: ResolvedModelConfig = field(kw_only=True)

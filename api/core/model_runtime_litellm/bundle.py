"""model_configs 行 → ModelInstance 供应件的装配与入口解析（ADR-5/7）。

`resolve_model_config_row` 是 `ModelManager` 分流与默认模型语义重定向共用的唯一解析
入口：provider 必须是 litellm 白名单字符串；`model` 参数先按条目 `name` 精确命中，
再按条目 `model` 列匹配唯一活跃条目；多解/零命中都返回 None（调用方回落旧路径）。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.helper.ssrf_proxy import validate_outbound_url
from core.model_config import encryption
from core.model_config.entities import SUPPORTED_LITELLM_PROVIDERS
from core.model_runtime_litellm.entities import (
    ModelConfigBundle,
    ModelConfigConfiguration,
    ResolvedModelConfig,
    _SimpleProvider,
)
from core.model_runtime_litellm.litellm_runtime import LiteLLMModelRuntime
from core.model_runtime_litellm.ssrf_client import require_proxy_for_custom_endpoint, shared_ssrf_sync_client
from graphon.model_runtime.entities.common_entities import I18nObject
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.entities.provider_entities import ConfigurateMethod, ProviderEntity
from graphon.model_runtime.model_providers.base.ai_model import AIModel
from graphon.model_runtime.model_providers.base.large_language_model import LargeLanguageModel
from graphon.model_runtime.model_providers.base.moderation_model import ModerationModel
from graphon.model_runtime.model_providers.base.rerank_model import RerankModel
from graphon.model_runtime.model_providers.base.speech2text_model import Speech2TextModel
from graphon.model_runtime.model_providers.base.text_embedding_model import TextEmbeddingModel
from graphon.model_runtime.model_providers.base.tts_model import TTSModel
from models.model_config import ModelConfig

logger = logging.getLogger(__name__)

_WRAPPER_BY_TYPE: dict[ModelType, type[AIModel]] = {
    ModelType.LLM: LargeLanguageModel,
    ModelType.TEXT_EMBEDDING: TextEmbeddingModel,
    ModelType.RERANK: RerankModel,
    ModelType.SPEECH2TEXT: Speech2TextModel,
    ModelType.TTS: TTSModel,
    ModelType.MODERATION: ModerationModel,
}


def resolve_model_config_row(
    session: Session, *, tenant_id: str, litellm_provider: str, model_type: ModelType, model: str
) -> ModelConfig | None:
    """配置库入口解析：白名单门槛 + name 精确优先 + model 列唯一活跃匹配。"""
    if litellm_provider not in SUPPORTED_LITELLM_PROVIDERS:
        return None
    base = select(ModelConfig).where(
        ModelConfig.tenant_id == tenant_id,
        ModelConfig.litellm_provider == litellm_provider,
        ModelConfig.model_type == model_type.value,
        ModelConfig.is_active.is_(True),
    )
    by_name = session.scalar(base.where(ModelConfig.name == model))
    if by_name is not None:
        return by_name
    by_model = list(session.scalars(base.where(ModelConfig.model == model)))
    if len(by_model) == 1:
        return by_model[0]
    if len(by_model) > 1:
        logger.warning(
            "ambiguous model_config resolution for tenant model",
            extra={"tenant_id": tenant_id, "litellm_provider": litellm_provider, "model": model},
        )
    return None


def build_model_config_bundle(*, row: ModelConfig) -> tuple[ModelConfigBundle, dict]:
    """配置行 → (bundle, credentials)。解密 + api_base SSRF 复验（resolve 层，第二层）。"""
    secrets = encryption.decrypt_model_config(row.tenant_id, row.encrypted_config)
    if row.api_base:
        validate_outbound_url(row.api_base)
    require_proxy_for_custom_endpoint(row.api_base)
    model_type = ModelType(row.model_type)
    resolved = ResolvedModelConfig(
        id=row.id,
        name=row.name,
        model_type=model_type,
        litellm_provider=row.litellm_provider,
        model=row.model,
        api_key=secrets.api_key,
        api_base=row.api_base,
        extra_headers=secrets.extra_headers or None,
        default_model_parameters=row.default_model_parameters,
        model_info=row.model_info,
    )
    runtime = LiteLLMModelRuntime(config=resolved, http_client=shared_ssrf_sync_client())
    provider_schema = ProviderEntity(
        provider=row.litellm_provider,
        provider_name=row.litellm_provider,
        label=I18nObject(en_US=row.name),
        supported_model_types=[model_type],
        configurate_methods=[ConfigurateMethod.CUSTOMIZABLE_MODEL],
    )
    bundle = ModelConfigBundle(
        configuration=ModelConfigConfiguration(
            tenant_id=row.tenant_id,
            provider=_SimpleProvider(provider=row.litellm_provider),
        ),
        model_type_instance=_WRAPPER_BY_TYPE[model_type](provider_schema=provider_schema, model_runtime=runtime),
        resolved=resolved,
    )
    credentials = {"api_key": secrets.api_key, "api_base": row.api_base, "extra_headers": secrets.extra_headers or {}}
    return bundle, credentials

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from libs.uuid_utils import uuidv7

from .base import TypeBase
from .types import AdjustedJSON, LongText, StringUUID


class ModelConfig(TypeBase):
    """独立模型配置条目（agent-model-config ADR-1：单表自包含，对齐 litellm ModelConfig 语义）。

    每条 = name(租户内唯一) + litellm_provider + model + api_base + encrypted_config
    (api_key/extra_headers 等 secret，tenant RSA 加密) + default_model_parameters + model_info。
    """

    __tablename__ = "model_configs"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="model_config_pkey"),
        sa.UniqueConstraint("tenant_id", "name", name="model_config_tenant_name_uniq"),
        sa.Index("model_config_tenant_type_idx", "tenant_id", "model_type"),
        sa.Index("model_config_tenant_type_model_idx", "tenant_id", "model_type", "model"),
    )

    id: Mapped[str] = mapped_column(
        StringUUID,
        primary_key=True,
        insert_default=lambda: str(uuidv7()),
        default_factory=lambda: str(uuidv7()),
        init=False,
    )
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # 存储 graphon ModelType.value（连字符形态）：llm / text-embedding / rerank / speech2text / tts / moderation；
    # 契约 wire 形态为下划线六值，出入参转换在 controller/service 边界完成。
    model_type: Mapped[str] = mapped_column(String(40), nullable=False)
    # litellm custom_llm_provider 字符串（openai / anthropic / gemini / deepseek / ...）
    litellm_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)
    # JSON 字符串：{"api_key": <密文>, "extra_headers": {k: <密文>}}，secret 字段逐个 tenant RSA 加密
    encrypted_config: Mapped[str] = mapped_column(LongText, nullable=False)
    api_base: Mapped[str | None] = mapped_column(String(1024), nullable=True, default=None)
    default_model_parameters: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True, default=None)
    model_info: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True, default=None)
    is_active: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.text("true"), default=True)
    created_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp(), init=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp(), onupdate=func.current_timestamp(), init=False
    )

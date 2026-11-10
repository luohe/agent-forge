"""独立模型配置库管理 service（agent-model-config ADR-1/2/7/9）。

- 写入路径（CRUD/启停/删除防护）与读取脱敏视图的单一入口；
- secret 字段只在 service 层加解密，controller 只见脱敏 DTO；
- api_base 保存时经 SSRF 校验（与 binding resolve/Node 拉取两处校验构成三层）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.helper.ssrf_proxy import validate_outbound_url
from core.model_config import encryption
from core.model_config.entities import ModelConfigCreatePayload, ModelConfigUpdatePayload
from core.model_runtime_litellm.bundle import build_model_config_bundle
from core.tools.errors import ToolSSRFError
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import AgentConfigDraft, AgentConfigSnapshot
from models.agent_config_entities import AgentSoulConfig
from models.dataset import Dataset
from models.model_config import ModelConfig
from models.provider import TenantDefaultModel


class ModelConfigNotFoundError(ValueError):
    """配置条目不存在或不属于当前租户（资源隐藏语义）。"""


class ModelConfigNameConflictError(ValueError):
    """(tenant_id, name) 冲突。"""


class ModelEndpointUnsafeError(ValueError):
    """api_base 未通过 SSRF 出站校验（契约 422）。"""


class ModelConfigInUseError(ValueError):
    """删除被引用；references 供前端展示引用清单（契约 409）。"""

    def __init__(self, references: list[dict[str, Any]]) -> None:
        self.references = references
        super().__init__(f"model config in use by {len(references)} reference(s)")


def _check_api_base(api_base: str | None) -> None:
    if api_base is None:
        return
    try:
        validate_outbound_url(api_base)
    except ToolSSRFError as error:
        raise ModelEndpointUnsafeError(str(error)) from error


def _wire_model_type(value: str) -> str:
    """存储形态（graphon .value，连字符）→ 契约 wire 形态（下划线六值，与前端 tab 键一致）。"""
    return value.replace("-", "_")


class ModelConfigService:
    def __init__(self, session: Session) -> None:
        self._session = session

    # ---------- 读取 ----------

    def list_configs(self, tenant_id: str, model_type: ModelType | None = None) -> list[ModelConfig]:
        stmt = select(ModelConfig).where(ModelConfig.tenant_id == tenant_id)
        if model_type is not None:
            stmt = stmt.where(ModelConfig.model_type == model_type.value)
        return list(self._session.scalars(stmt.order_by(ModelConfig.created_at)))

    def get_config(self, tenant_id: str, config_id: str) -> ModelConfig:
        row = self._session.scalar(
            select(ModelConfig).where(ModelConfig.id == config_id, ModelConfig.tenant_id == tenant_id)
        )
        if row is None:
            raise ModelConfigNotFoundError(config_id)
        return row

    @staticmethod
    def to_dto(row: ModelConfig) -> dict[str, Any]:
        """脱敏视图（契约 DTO）：secret 值绝不出 console。"""
        peek = encryption.peek_encrypted_config(row.encrypted_config)
        return {
            "id": row.id,
            "name": row.name,
            "model_type": _wire_model_type(row.model_type),
            "litellm_provider": row.litellm_provider,
            "model": row.model,
            "api_base": row.api_base,
            "default_model_parameters": row.default_model_parameters,
            "model_info": row.model_info,
            "is_active": row.is_active,
            "has_api_key": peek["has_api_key"],
            "extra_header_keys": peek["extra_header_keys"],
            "created_at": int(row.created_at.timestamp()),
            "updated_at": int(row.updated_at.timestamp()),
        }

    # ---------- 写入 ----------

    def create(self, tenant_id: str, created_by: str | None, payload: ModelConfigCreatePayload) -> ModelConfig:
        _check_api_base(payload.api_base)
        if self._name_exists(tenant_id, payload.name, exclude_id=None):
            raise ModelConfigNameConflictError(payload.name)
        row = ModelConfig(
            tenant_id=tenant_id,
            name=payload.name,
            model_type=payload.model_type.value,
            litellm_provider=payload.litellm_provider,
            model=payload.model,
            encrypted_config=encryption.encrypt_model_config(tenant_id, payload.api_key, payload.extra_headers),
            api_base=payload.api_base,
            default_model_parameters=payload.default_model_parameters,
            model_info=payload.model_info,
            is_active=True,
            created_by=created_by,
        )
        self._session.add(row)
        try:
            self._session.flush()
        except IntegrityError as error:
            # 并发 confirm/创建撞 (tenant_id, name) 唯一约束：预检不原子，兜底映射 409。
            raise ModelConfigNameConflictError(payload.name) from error
        return row

    def update(self, tenant_id: str, config_id: str, payload: ModelConfigUpdatePayload) -> ModelConfig:
        row = self.get_config(tenant_id, config_id)
        _check_api_base(payload.api_base)
        # 身份字段防护：被引用条目改写 name/model/litellm_provider/model_type 会静默 orphan
        # 引用方（dataset 按 (provider, model) 匹配、tenant_default_models 按 (provider, name)
        # 匹配、Agent 按 id 但不感知语义漂移），且删除防护的引用扫描从此扫不到旧键，必须先拒。
        identity_changing = (
            (payload.name is not None and payload.name != row.name)
            or (payload.model is not None and payload.model != row.model)
            or (payload.litellm_provider is not None and payload.litellm_provider != row.litellm_provider)
            or (payload.model_type is not None and payload.model_type.value != row.model_type)
        )
        if identity_changing:
            references = self.find_references(row)
            if references:
                raise ModelConfigInUseError(references)
        if payload.name is not None and payload.name != row.name:
            if self._name_exists(tenant_id, payload.name, exclude_id=row.id):
                raise ModelConfigNameConflictError(payload.name)
            row.name = payload.name
        if payload.model_type is not None:
            row.model_type = payload.model_type.value
        if payload.litellm_provider is not None:
            row.litellm_provider = payload.litellm_provider
        if payload.model is not None:
            row.model = payload.model
        if payload.api_base is not None:
            row.api_base = payload.api_base
        if payload.default_model_parameters is not None:
            row.default_model_parameters = payload.default_model_parameters
        if payload.model_info is not None:
            row.model_info = payload.model_info
        if payload.is_active is not None:
            row.is_active = payload.is_active
        if payload.api_key is not None or payload.extra_headers is not None:
            current = encryption.decrypt_model_config(tenant_id, row.encrypted_config)
            extra_headers = current.extra_headers
            if payload.extra_headers is not None:
                # 按键合并而非整体替换：console 拿不到既有 secret 明文，update payload 只携带
                # 用户改动的头键。未携带的键保留；键值传空串表示删除该键。
                extra_headers = dict(current.extra_headers)
                for key, value in payload.extra_headers.items():
                    if value == "":
                        extra_headers.pop(key, None)
                    else:
                        extra_headers[key] = value
            row.encrypted_config = encryption.encrypt_model_config(
                tenant_id,
                payload.api_key if payload.api_key is not None else current.api_key,
                extra_headers,
            )
        self._session.flush()
        return row

    def set_active(self, tenant_id: str, config_id: str, active: bool) -> ModelConfig:
        row = self.get_config(tenant_id, config_id)
        row.is_active = active
        self._session.flush()
        return row

    def probe(self, tenant_id: str, config_id: str) -> None:
        """契约 §6 探测：用当前存储凭据对端点做最小真实调用。

        探测函数即 `LiteLLMModelRuntime.validate_model_credentials`（LLM 一发 ping /
        embedding 短文本 / rerank 单对）；结果不落库。错误语义交给 controller 映射：
        解密失败 / 不支持的模型类型 → ValueError 族（400）；上游失败 → graphon InvokeError
        族（502）；api_base SSRF 拒 → ToolSSRFError（422）。
        """
        row = self.get_config(tenant_id, config_id)
        bundle, _ = build_model_config_bundle(row=row)
        bundle.model_type_instance.model_runtime.validate_model_credentials(
            provider=row.litellm_provider,
            model_type=ModelType(row.model_type),
            model=row.model,
            credentials={},
        )

    def delete(self, tenant_id: str, config_id: str) -> None:
        row = self.get_config(tenant_id, config_id)
        references = self.find_references(row)
        if references:
            raise ModelConfigInUseError(references)
        self._session.delete(row)
        self._session.flush()

    # ---------- 引用防护 ----------

    def find_references(self, row: ModelConfig) -> list[dict[str, Any]]:
        """按目标语义检查三类引用（ADR-6 配置库 + 两套引用）；返回可展示的引用清单。"""
        references: list[dict[str, Any]] = []
        references.extend(self._default_model_references(row))
        references.extend(self._dataset_references(row))
        references.extend(self._agent_references(row))
        return references

    def _default_model_references(self, row: ModelConfig) -> list[dict[str, Any]]:
        stmt = select(TenantDefaultModel).where(
            TenantDefaultModel.tenant_id == row.tenant_id,
            TenantDefaultModel.provider_name == row.litellm_provider,
            TenantDefaultModel.model_name == row.name,
        )
        return [
            {"kind": "default_model", "model_type": _wire_model_type(str(item.model_type)), "id": item.id}
            for item in self._session.scalars(stmt)
        ]

    def _dataset_references(self, row: ModelConfig) -> list[dict[str, Any]]:
        stmt = select(Dataset).where(
            Dataset.tenant_id == row.tenant_id,
            Dataset.embedding_model_provider == row.litellm_provider,
            Dataset.embedding_model == row.model,
        )
        return [{"kind": "dataset", "id": item.id, "name": item.name} for item in self._session.scalars(stmt)]

    def _agent_references(self, row: ModelConfig) -> list[dict[str, Any]]:
        """租户维度行扫描 + Python 精筛 credential_ref.id（删除为低频管理操作，量级可控）。"""
        references: list[dict[str, Any]] = []
        for model_cls, kind in ((AgentConfigDraft, "agent_draft"), (AgentConfigSnapshot, "agent_snapshot")):
            stmt = select(model_cls).where(model_cls.tenant_id == row.tenant_id)
            for item in self._session.scalars(stmt):
                ref_id = self._model_config_ref_id(item)
                if ref_id == row.id:
                    references.append({"kind": kind, "id": item.id, "agent_id": item.agent_id})
        seen = set()
        return [ref for ref in references if not (ref["id"] in seen or seen.add(ref["id"]))]

    @staticmethod
    def _model_config_ref_id(item: AgentConfigDraft | AgentConfigSnapshot) -> str | None:
        config = item.config_snapshot
        if config is None or not isinstance(config, (AgentSoulConfig, dict)):
            return None
        model = config.model if isinstance(config, AgentSoulConfig) else (config.get("model") or {})
        ref = getattr(model, "credential_ref", None) if not isinstance(model, dict) else model.get("credential_ref")
        if ref is None:
            return None
        ref_type = getattr(ref, "type", None) if not isinstance(ref, dict) else ref.get("type")
        ref_id = getattr(ref, "id", None) if not isinstance(ref, dict) else ref.get("id")
        return ref_id if ref_type == "model_config" else None

    def _name_exists(self, tenant_id: str, name: str, exclude_id: str | None) -> bool:
        stmt = select(ModelConfig.id).where(ModelConfig.tenant_id == tenant_id, ModelConfig.name == name)
        if exclude_id is not None:
            stmt = stmt.where(ModelConfig.id != exclude_id)
        return self._session.scalar(stmt) is not None

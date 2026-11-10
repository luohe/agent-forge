"""独立模型配置库管理 service（agent-model-config ADR-1/2/7/9）。

- 写入路径（CRUD/启停/删除防护）与读取脱敏视图的单一入口；
- secret 字段只在 service 层加解密，controller 只见脱敏 DTO；
- api_base 保存时经 SSRF 校验（与 binding resolve/Node 拉取两处校验构成三层）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.agent_sdk.node.model_proxy.adapters.provider_credentials import aihubmix_host, aihubmix_target
from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_AIHUBMIX_PROVIDER, provider_capability
from core.helper.encrypter import decrypt_token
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
from models.provider import (
    ProviderCredential,
    ProviderModelCredential,
    ProviderModelSetting,
    TenantDefaultModel,
)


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

    # ---------- Aihubmix 迁移导入（契约 §8，兼容期工具，ADR-2/3） ----------

    def preview_aihubmix_import(self, tenant_id: str) -> dict[str, Any]:
        """预览：翻译旧 aihubmix 插件凭据为目标条目形态，不落库、不出 secret。

        target 只带 has_api_key / extra_header_keys 形态信息；skipped 附 reason。
        source/target 的 model_type 出契约 wire 形态（下划线六值）。
        """
        plan = self._build_aihubmix_plan(tenant_id)
        return {
            "items": [
                {
                    "source": _wire_source(item.source),
                    "target": {**item.target, "model_type": _wire_model_type(item.target["model_type"])},
                    "action": item.action,
                    "existing_id": item.existing_id,
                }
                for item in plan.items
            ],
            "skipped": [{**s, "source": _wire_source(s["source"])} for s in plan.skipped],
        }

    def confirm_aihubmix_import(self, tenant_id: str, created_by: str | None) -> dict[str, Any]:
        """确认：与 preview 同款翻译（无状态，天然幂等），未命中四元组的条目落库。

        按 (tenant, model, litellm_provider, api_base) 去重复用既有条目；返回本次
        imported/reused 计数与新建条目的脱敏 DTO。
        """
        plan = self._build_aihubmix_plan(tenant_id)
        created: list[dict[str, Any]] = []
        for item in plan.items:
            if item.action != "create":
                continue
            if item.api_key_plaintext is None:
                continue  # 防御：create 候选必然带可解密明文（翻译步已校验）
            row = self.create(
                tenant_id,
                created_by,
                ModelConfigCreatePayload(
                    name=item.target["name"],
                    model_type=ModelType(item.target["model_type"]),
                    litellm_provider=item.target["litellm_provider"],
                    model=item.target["model"],
                    api_base=item.target["api_base"],
                    api_key=item.api_key_plaintext,
                    extra_headers=dict(_AIHUBMIX_MIGRATED_EXTRA_HEADERS),
                ),
            )
            created.append(self.to_dto(row))
        imported = len(created)
        return {"imported": imported, "reused": len(plan.items) - imported, "items": created}

    def _build_aihubmix_plan(self, tenant_id: str) -> _AihubmixPlan:
        rows = self.list_configs(tenant_id)
        key_to_existing = {(c.model, c.litellm_provider, c.api_base): c for c in rows}
        key_to_item: dict[tuple[str, str, str | None], _AihubmixPlanItem] = {}
        taken_names = {c.name for c in rows}
        items: list[_AihubmixPlanItem] = []
        skipped: list[dict[str, Any]] = []

        for source, raw_config, model, model_type in self._enumerate_legacy_credentials(tenant_id, skipped):
            try:
                values = json.loads(raw_config)
            except (TypeError, json.JSONDecodeError):
                skipped.append({"source": source, "reason": SKIP_REASON_INVALID_PAYLOAD})
                continue
            candidate, reason = self._translate_candidate(tenant_id, source, values, model, model_type)
            if candidate is None:
                skipped.append({"source": source, "reason": reason})
                continue
            key = (candidate.model, candidate.litellm_provider, candidate.api_base)
            existing = key_to_existing.get(key)
            if existing is not None:
                items.append(candidate.to_plan_item(action="reuse", name=existing.name, existing_id=existing.id))
                continue
            first = key_to_item.get(key)
            if first is not None:
                # 本次迁移内的四元组重复（典型：per-model 与 provider 级凭据覆盖同一模型）：
                # 首条（per-model 优先枚举）创建，后续计入 reused。
                items.append(candidate.to_plan_item(action="reuse", name=first.target["name"], existing_id=None))
                continue
            name = _unique_config_name(taken_names, f"aihubmix-{candidate.model}")
            taken_names.add(name)
            item = candidate.to_plan_item(action="create", name=name, existing_id=None)
            key_to_item[key] = item
            items.append(item)
        return _AihubmixPlan(items=items, skipped=skipped)

    def _enumerate_legacy_credentials(
        self, tenant_id: str, skipped: list[dict[str, Any]]
    ) -> list[tuple[dict[str, Any], str, str, str]]:
        """枚举两条旧凭据表，产出 (source 描述, encrypted_config 原文, model, model_type)。

        模型级凭据一行一候选（model 自带）；provider 级凭据按引用侧并集展开为
        每模型一候选，取不到模型的整行入 skipped（不产出条目）。
        """
        aliases = _aihubmix_aliases()
        found: list[tuple[dict[str, Any], str, str, str]] = []

        model_rows = self._session.scalars(
            select(ProviderModelCredential).where(
                ProviderModelCredential.tenant_id == tenant_id,
                ProviderModelCredential.provider_name.in_(aliases),
            )
        )
        for row in model_rows:
            source = {
                "credential_kind": "provider_model",
                "credential_id": row.id,
                "credential_name": row.credential_name,
                "provider_name": row.provider_name,
                "model": row.model_name,
                "model_type": row.model_type.value,
            }
            found.append((source, row.encrypted_config, row.model_name, row.model_type.value))

        provider_rows = list(
            self._session.scalars(
                select(ProviderCredential).where(
                    ProviderCredential.tenant_id == tenant_id,
                    ProviderCredential.provider_name.in_(aliases),
                )
            )
        )
        if provider_rows:
            models = self._provider_level_model_set(tenant_id, aliases)
            for row in provider_rows:
                source = {
                    "credential_kind": "provider",
                    "credential_id": row.id,
                    "credential_name": row.credential_name,
                    "provider_name": row.provider_name,
                    "model": None,
                    "model_type": None,
                }
                if not models:
                    skipped.append({"source": source, "reason": SKIP_REASON_NO_ASSOCIATED_MODEL})
                    continue
                for model, model_type in sorted(models):
                    found.append(
                        ({**source, "model": model, "model_type": model_type}, row.encrypted_config, model, model_type)
                    )
        return found

    def _provider_level_model_set(self, tenant_id: str, aliases: frozenset[str]) -> set[tuple[str, str]]:
        """provider 级凭据的模型集合：引用侧五源并集（管理模型/设置/默认/数据集/Agent）。"""
        models: set[tuple[str, str]] = set()
        models.update(
            (name, ModelType(mtype).value if not isinstance(mtype, ModelType) else mtype.value)
            for name, mtype in self._session.execute(
                select(ProviderModelSetting.model_name, ProviderModelSetting.model_type).where(
                    ProviderModelSetting.tenant_id == tenant_id,
                    ProviderModelSetting.provider_name.in_(aliases),
                )
            )
        )
        models.update(
            (name, ModelType(mtype).value if not isinstance(mtype, ModelType) else mtype.value)
            for name, mtype in self._session.execute(
                select(TenantDefaultModel.model_name, TenantDefaultModel.model_type).where(
                    TenantDefaultModel.tenant_id == tenant_id,
                    TenantDefaultModel.provider_name.in_(aliases),
                )
            )
        )
        models.update(
            (name, ModelType.TEXT_EMBEDDING.value)
            for (name,) in self._session.execute(
                select(Dataset.embedding_model).where(
                    Dataset.tenant_id == tenant_id,
                    Dataset.embedding_model_provider.in_(aliases),
                )
            )
        )
        models.update((name, ModelType.LLM.value) for name in self._legacy_agent_models(tenant_id, aliases))
        return models

    def _legacy_agent_models(self, tenant_id: str, aliases: frozenset[str]) -> set[str]:
        """Agent draft/snapshot 里老形态（插件三段 id provider）引用的模型名集合。"""
        found: set[str] = set()
        for model_cls in (AgentConfigDraft, AgentConfigSnapshot):
            for item in self._session.scalars(select(model_cls).where(model_cls.tenant_id == tenant_id)):
                config = item.config_snapshot
                if config is None or not isinstance(config, (AgentSoulConfig, dict)):
                    continue
                model = config.model if isinstance(config, AgentSoulConfig) else (config.get("model") or None)
                if not model:
                    continue
                provider = (
                    getattr(model, "model_provider", None)
                    if not isinstance(model, dict)
                    else model.get("model_provider")
                )
                name = getattr(model, "model", None) if not isinstance(model, dict) else model.get("model")
                if provider in aliases and name:
                    found.add(name)
        return found

    @staticmethod
    def _translate_candidate(
        tenant_id: str,
        source: dict[str, Any],
        values: Any,
        model: str,
        model_type: str,
    ) -> tuple[_AihubmixCandidate | None, str | None]:
        """aihubmix_target 三分支翻译 + 凭据/端点可迁移性校验（preview 即暴露 skip 原因）。"""
        if not isinstance(values, dict):
            return None, SKIP_REASON_INVALID_PAYLOAD
        encrypted_key = values.get("api_key")
        if not isinstance(encrypted_key, str) or not encrypted_key.strip():
            return None, SKIP_REASON_MISSING_API_KEY
        try:
            plaintext = decrypt_token(tenant_id, encrypted_key).strip()
        except Exception:
            return None, SKIP_REASON_MISSING_API_KEY
        if not plaintext:
            return None, SKIP_REASON_MISSING_API_KEY
        litellm_provider, api_base = aihubmix_target(model, aihubmix_host(values))
        try:
            validate_outbound_url(api_base)
        except ToolSSRFError:
            return None, SKIP_REASON_ENDPOINT_UNSAFE
        return (
            _AihubmixCandidate(
                source=source,
                model=model,
                model_type=model_type,
                litellm_provider=litellm_provider,
                api_base=api_base,
                api_url_source=values.get("api_url"),
                api_key_plaintext=plaintext,
            ),
            None,
        )


# ---------------------------------------------------------------------------
# Aihubmix 导入内部结构（模块级，服务方法共享）
# ---------------------------------------------------------------------------

# ADR-3 后果条款：历史 `APP-Code: Dify2025` 常量运行时注入在导入时物化为条目
# extra_headers（secret 加密落库），保持迁移前后出站行为等价。
_AIHUBMIX_MIGRATED_EXTRA_HEADERS = {"APP-Code": "Dify2025"}

SKIP_REASON_NO_ASSOCIATED_MODEL = "no_associated_model"
SKIP_REASON_MISSING_API_KEY = "missing_api_key"
SKIP_REASON_ENDPOINT_UNSAFE = "endpoint_unsafe"
SKIP_REASON_INVALID_PAYLOAD = "invalid_credential_payload"


def _aihubmix_aliases() -> frozenset[str]:
    capability = provider_capability(BUILTIN_AIHUBMIX_PROVIDER)
    return capability.aliases if capability is not None else frozenset({BUILTIN_AIHUBMIX_PROVIDER})


def _wire_source(source: dict[str, Any]) -> dict[str, Any]:
    """preview/skipped 的 source 描述里 model_type 转契约 wire 形态（可为 None）。"""
    model_type = source.get("model_type")
    return {**source, "model_type": _wire_model_type(model_type) if model_type else None}


def _unique_config_name(taken: set[str], base: str) -> str:
    if base not in taken:
        return base
    index = 2
    while f"{base}-{index}" in taken:
        index += 1
    return f"{base}-{index}"


@dataclass(frozen=True, slots=True)
class _AihubmixCandidate:
    """一条可迁移候选。api_key_plaintext 只在进程内存，绝不出 preview DTO。"""

    source: dict[str, Any]
    model: str
    model_type: str
    litellm_provider: str
    api_base: str
    api_url_source: Any
    api_key_plaintext: str

    def to_plan_item(self, action: str, name: str, existing_id: str | None) -> _AihubmixPlanItem:
        source_view = {**self.source, "api_url": self.api_url_source}
        return _AihubmixPlanItem(
            source=source_view,
            target={
                "name": name,
                "model_type": self.model_type,
                "litellm_provider": self.litellm_provider,
                "model": self.model,
                "api_base": self.api_base,
                "has_api_key": True,
                "extra_header_keys": list(_AIHUBMIX_MIGRATED_EXTRA_HEADERS),
            },
            action=action,
            existing_id=existing_id,
            api_key_plaintext=self.api_key_plaintext,
        )


@dataclass(frozen=True, slots=True)
class _AihubmixPlanItem:
    source: dict[str, Any]
    target: dict[str, Any]
    action: str  # "create" | "reuse"
    existing_id: str | None
    api_key_plaintext: str | None


@dataclass(frozen=True, slots=True)
class _AihubmixPlan:
    items: list[_AihubmixPlanItem]
    skipped: list[dict[str, Any]]

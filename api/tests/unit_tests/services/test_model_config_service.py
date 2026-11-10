"""model_config_service 单元测试（agent-model-config Phase 1.3）。

加密层用确定性 stub 替换（真实 RSA 属 libs/rsa 的既有测试面）；
DB 走 sqlite_session 真 ORM，覆盖 CRUD/冲突/SSRF/删除防护三类引用。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.model_config import encryption
from core.model_config.entities import ModelConfigCreatePayload, ModelConfigUpdatePayload
from graphon.model_runtime.entities.model_entities import ModelType
from models.agent import AgentConfigDraft
from models.agent_config_entities import AgentSoulConfig, AgentSoulModelConfig
from models.dataset import Dataset
from models.model_config import ModelConfig
from models.provider import (
    ProviderCredential,
    ProviderModelCredential,
    ProviderModelSetting,
    TenantDefaultModel,
)
from services import model_config_service as svc_module
from services.model_config_service import (
    ModelConfigInUseError,
    ModelConfigNameConflictError,
    ModelConfigNotFoundError,
    ModelConfigService,
)

TENANT_ID = "00000000-0000-0000-0000-0000000000a1"
OTHER_TENANT = "00000000-0000-0000-0000-0000000000b2"


@pytest.fixture(autouse=True)
def _stub_encryption(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        encryption,
        "encrypt_model_config",
        lambda tenant_id, api_key, extra_headers=None: json.dumps(
            {"api_key": f"enc:{api_key}", "extra_headers": {k: f"enc:{v}" for k, v in (extra_headers or {}).items()}}
        ),
    )
    monkeypatch.setattr(
        encryption,
        "decrypt_model_config",
        lambda tenant_id, blob: encryption.ModelConfigSecrets(
            api_key=json.loads(blob)["api_key"].removeprefix("enc:"),
            extra_headers={k: v.removeprefix("enc:") for k, v in json.loads(blob).get("extra_headers", {}).items()},
        ),
    )


def _payload(**overrides) -> ModelConfigCreatePayload:
    base = {
        "name": "gpt-4o-prod",
        "model_type": ModelType.LLM.value,
        "litellm_provider": "openai",
        "model": "gpt-4o",
        "api_key": "sk-1",
    }
    base.update(overrides)
    return ModelConfigCreatePayload(**base)


@pytest.fixture
def service(sqlite_session: Session) -> ModelConfigService:
    return ModelConfigService(sqlite_session)


class TestCreate:
    def test_create_persists_encrypted_and_active(self, service: ModelConfigService):
        row = service.create(TENANT_ID, "acct-1", _payload(extra_headers={"APP-Code": "Dify2025"}))
        assert row.id
        assert row.is_active
        assert row.created_by == "acct-1"
        blob = json.loads(row.encrypted_config)
        assert blob["api_key"] == "enc:sk-1"
        assert blob["extra_headers"]["APP-Code"] == "enc:Dify2025"
        assert "sk-1" not in json.dumps({k: v for k, v in blob.items() if k != "api_key"})

    def test_same_name_same_tenant_conflicts(self, service: ModelConfigService):
        service.create(TENANT_ID, None, _payload())
        with pytest.raises(ModelConfigNameConflictError):
            service.create(TENANT_ID, None, _payload())

    def test_same_name_other_tenant_allowed(self, service: ModelConfigService):
        service.create(TENANT_ID, None, _payload())
        row = service.create(OTHER_TENANT, None, _payload())
        assert row.tenant_id == OTHER_TENANT

    def test_unsafe_api_base_rejected(self, service: ModelConfigService):
        with pytest.raises(ValueError):
            service.create(TENANT_ID, None, _payload(api_base="http://169.254.169.254/latest/meta-data"))


class TestReadAndDto:
    def test_cross_tenant_get_hidden(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload())
        with pytest.raises(ModelConfigNotFoundError):
            service.get_config(OTHER_TENANT, row.id)

    def test_list_filters_by_model_type(self, service: ModelConfigService):
        service.create(TENANT_ID, None, _payload())
        service.create(
            TENANT_ID, None, _payload(name="bge-emb", model_type=ModelType.TEXT_EMBEDDING.value, model="bge-m3")
        )
        assert len(service.list_configs(TENANT_ID)) == 2
        only_llm = service.list_configs(TENANT_ID, ModelType.LLM)
        assert [c.name for c in only_llm] == ["gpt-4o-prod"]

    def test_dto_never_leaks_secret_values(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload(extra_headers={"APP-Code": "Dify2025"}))
        dto = service.to_dto(row)
        assert dto["has_api_key"] is True
        assert dto["extra_header_keys"] == ["APP-Code"]
        assert "sk-1" not in json.dumps(dto)
        assert "Dify2025" not in json.dumps(dto)
        assert dto["model_type"] == "llm"
        assert isinstance(dto["created_at"], int)

    def test_dto_model_type_uses_underscore_wire_form(self, service: ModelConfigService):
        """契约 wire 形态为下划线六值（前端 tab 键）；存储仍为 graphon 连字符值。"""
        row = service.create(
            TENANT_ID, None, _payload(name="bge-emb", model_type=ModelType.TEXT_EMBEDDING.value, model="bge-m3")
        )
        assert service.to_dto(row)["model_type"] == "text_embedding"


class TestUpdate:
    def test_secret_omitted_keeps_existing(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload(extra_headers={"APP-Code": "Dify2025"}))
        service.update(TENANT_ID, row.id, ModelConfigUpdatePayload(name="renamed"))
        blob = json.loads(row.encrypted_config)
        assert blob["api_key"] == "enc:sk-1"
        assert blob["extra_headers"]["APP-Code"] == "enc:Dify2025"

    def test_api_key_rotation_reencrypts(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload())
        service.update(TENANT_ID, row.id, ModelConfigUpdatePayload(api_key="sk-2"))
        assert json.loads(row.encrypted_config)["api_key"] == "enc:sk-2"

    def test_extra_headers_merge_per_key(self, service: ModelConfigService):
        # 编辑表单语义（Phase 4）：payload 只携带"用户改动"的头键；
        # 未携带的键保留旧值，键值传空串表示删除该键。绝不整体替换——
        # console 端拿不到既有 secret 明文，整体替换会静默丢弃未改动的头。
        row = service.create(
            TENANT_ID,
            None,
            _payload(extra_headers={"APP-Code": "Dify2025", "X-Trace": "t-1"}),
        )
        service.update(
            TENANT_ID,
            row.id,
            ModelConfigUpdatePayload(extra_headers={"X-Trace": "t-2", "X-Old": ""}),
        )
        headers = json.loads(row.encrypted_config)["extra_headers"]
        assert headers["APP-Code"] == "enc:Dify2025"  # 未携带 → 保留
        assert headers["X-Trace"] == "enc:t-2"  # 覆盖
        assert "X-Old" not in headers  # 空串 → 删除

    def test_extra_headers_all_blank_clears_them(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload(extra_headers={"APP-Code": "Dify2025"}))
        service.update(TENANT_ID, row.id, ModelConfigUpdatePayload(extra_headers={"APP-Code": ""}))
        assert json.loads(row.encrypted_config)["extra_headers"] == {}

    def test_rename_conflict(self, service: ModelConfigService):
        service.create(TENANT_ID, None, _payload())
        second = service.create(TENANT_ID, None, _payload(name="second-cfg"))
        with pytest.raises(ModelConfigNameConflictError):
            service.update(TENANT_ID, second.id, ModelConfigUpdatePayload(name="gpt-4o-prod"))

    def test_blank_api_key_rejected(self):
        with pytest.raises(ValueError):
            ModelConfigCreatePayload(
                name="x",
                model_type=ModelType.LLM,
                litellm_provider="openai",
                model="gpt-4o",
                api_key="  ",
            )
        with pytest.raises(ValueError):
            ModelConfigUpdatePayload(api_key="")

    def test_update_api_base_shape_validated(self):
        with pytest.raises(ValueError, match="http"):
            ModelConfigUpdatePayload(api_base="not-a-url")

    def test_identity_change_blocked_when_referenced(self, service: ModelConfigService, sqlite_session: Session):
        """被引用条目的身份字段（name/model/litellm_provider/model_type）改写会静默 orphan
        引用方（dataset 按 model 匹配、default_model 按 name 匹配），必须拒绝。"""
        row = service.create(TENANT_ID, None, _payload())
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=TENANT_ID,
                model_type=ModelType.LLM.value,
                provider_name="openai",
                model_name="gpt-4o-prod",
            )
        )
        sqlite_session.flush()

        for payload in (
            ModelConfigUpdatePayload(name="renamed"),
            ModelConfigUpdatePayload(model="gpt-5"),
            ModelConfigUpdatePayload(litellm_provider="anthropic"),
            ModelConfigUpdatePayload(model_type=ModelType.RERANK),
        ):
            with pytest.raises(ModelConfigInUseError) as excinfo:
                service.update(TENANT_ID, row.id, payload)
            assert any(ref["kind"] == "default_model" for ref in excinfo.value.references)

    def test_non_identity_fields_still_updatable_when_referenced(
        self, service: ModelConfigService, sqlite_session: Session
    ):
        row = service.create(TENANT_ID, None, _payload())
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=TENANT_ID,
                model_type=ModelType.LLM.value,
                provider_name="openai",
                model_name="gpt-4o-prod",
            )
        )
        sqlite_session.flush()
        service.update(TENANT_ID, row.id, ModelConfigUpdatePayload(api_base="https://gw.example/v1", is_active=False))
        assert row.api_base == "https://gw.example/v1"
        assert row.is_active is False

    def test_identity_change_allowed_when_unreferenced(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload())
        service.update(TENANT_ID, row.id, ModelConfigUpdatePayload(model="gpt-5", name="renamed"))
        assert row.model == "gpt-5"
        assert row.name == "renamed"

    def test_concurrent_create_integrity_error_maps_to_conflict(
        self, service: ModelConfigService, sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        """并发 confirm 撞 (tenant,name) 唯一约束 → 409 语义，不逃逸为 500。"""
        service.create(TENANT_ID, None, _payload())
        monkeypatch.setattr(ModelConfigService, "_name_exists", lambda self, *a, **k: False)
        with pytest.raises(ModelConfigNameConflictError):
            service.create(TENANT_ID, None, _payload())


class TestSetActiveAndDeleteProtection:
    def test_set_active_toggle(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload())
        service.set_active(TENANT_ID, row.id, False)
        assert row.is_active is False

    def test_delete_unreferenced(self, service: ModelConfigService, sqlite_session: Session):
        row = service.create(TENANT_ID, None, _payload())
        service.delete(TENANT_ID, row.id)
        assert sqlite_session.get(ModelConfig, row.id) is None

    def test_default_model_reference_blocks_delete(self, service: ModelConfigService, sqlite_session: Session):
        row = service.create(TENANT_ID, None, _payload())
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=TENANT_ID,
                model_type=ModelType.LLM.value,
                provider_name="openai",
                model_name="gpt-4o-prod",
            )
        )
        sqlite_session.flush()
        with pytest.raises(ModelConfigInUseError) as excinfo:
            service.delete(TENANT_ID, row.id)
        assert any(ref["kind"] == "default_model" for ref in excinfo.value.references)

    def test_dataset_reference_blocks_delete(self, service: ModelConfigService, sqlite_session: Session):
        row = service.create(TENANT_ID, None, _payload(name="emb", model="bge-m3"))
        sqlite_session.add(
            Dataset(
                tenant_id=TENANT_ID,
                name="kb",
                created_by=TENANT_ID,
                embedding_model_provider="openai",
                embedding_model="bge-m3",
            )
        )
        sqlite_session.flush()
        with pytest.raises(ModelConfigInUseError) as excinfo:
            service.delete(TENANT_ID, row.id)
        assert any(ref["kind"] == "dataset" for ref in excinfo.value.references)

    def test_other_tenant_reference_does_not_block(self, service: ModelConfigService, sqlite_session: Session):
        row = service.create(TENANT_ID, None, _payload())
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=OTHER_TENANT, model_type=ModelType.LLM.value, provider_name="openai", model_name="gpt-4o-prod"
            )
        )
        sqlite_session.flush()
        service.delete(TENANT_ID, row.id)
        assert sqlite_session.get(ModelConfig, row.id) is None


class TestProbeContract:
    """契约 §6：probe 直连 LiteLLM runtime 探测，litellm 出站全 mock。"""

    def test_probe_llm_invokes_minimal_ping(self, service: ModelConfigService, monkeypatch: pytest.MonkeyPatch):
        row = service.create(TENANT_ID, None, _payload())
        captured: dict = {}

        def fake_completion(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message={"content": "", "role": "assistant"}, finish_reason="stop")],
                usage=None,
                system_fingerprint=None,
            )

        import litellm

        monkeypatch.setattr(litellm, "completion", fake_completion)
        service.probe(TENANT_ID, row.id)

        assert captured["model"] == "gpt-4o"
        assert captured["custom_llm_provider"] == "openai"
        assert captured["api_key"] == "sk-1"
        assert captured["max_tokens"] == 1
        assert captured["messages"] == [{"role": "user", "content": "ping"}]

    def test_probe_missing_config_raises_not_found(self, service: ModelConfigService):
        with pytest.raises(ModelConfigNotFoundError):
            service.probe(TENANT_ID, "00000000-0000-0000-0000-000000000099")

    def test_probe_tts_rejected_as_unprobable(self, service: ModelConfigService):
        row = service.create(TENANT_ID, None, _payload(model_type=ModelType.TTS.value, name="tts-1", model="tts-voice"))
        with pytest.raises(ValueError, match="does not support endpoint probing"):
            service.probe(TENANT_ID, row.id)


AIHUBMIX_CANONICAL = "langgenius/aihubmix/aihubmix"


def _legacy_blob(**values) -> str:
    """旧插件凭据表形态：secret 字段为整串加密 token，api_url 等字段明文。"""
    base = {"api_key": "enc:sk-legacy", "api_url": "https://api.inferera.com"}
    base.update(values)
    return json.dumps(base)


def _add_model_credential(
    session: Session, model: str, model_type: ModelType = ModelType.LLM, tenant: str = TENANT_ID, **values
) -> ProviderModelCredential:
    row = ProviderModelCredential(
        tenant_id=tenant,
        provider_name=AIHUBMIX_CANONICAL,
        model_name=model,
        model_type=model_type,
        credential_name="default",
        encrypted_config=_legacy_blob(**values),
    )
    session.add(row)
    session.flush()
    return row


def _add_provider_credential(session: Session, tenant: str = TENANT_ID, **values) -> ProviderCredential:
    row = ProviderCredential(
        tenant_id=tenant,
        provider_name=AIHUBMIX_CANONICAL,
        credential_name="shared",
        encrypted_config=_legacy_blob(**values),
    )
    session.add(row)
    session.flush()
    return row


@pytest.fixture
def legacy_decrypt_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(svc_module, "decrypt_token", lambda tenant_id, token: token.removeprefix("enc:"))


class TestAihubmixImport:
    """契约 §8：旧 aihubmix 插件凭据 → 配置库条目的迁移导入（ADR-2/3）。"""

    def test_preview_translates_three_branches(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(sqlite_session, "claude-sonnet-4-5")
        _add_model_credential(sqlite_session, "gemini-2.5-pro")
        _add_model_credential(sqlite_session, "glm-4.6")

        preview = service.preview_aihubmix_import(TENANT_ID)

        by_model = {item["target"]["model"]: item["target"] for item in preview["items"]}
        assert by_model["claude-sonnet-4-5"]["litellm_provider"] == "anthropic"
        assert by_model["claude-sonnet-4-5"]["api_base"] == "https://api.inferera.com"
        assert by_model["gemini-2.5-pro"]["litellm_provider"] == "gemini"
        assert by_model["gemini-2.5-pro"]["api_base"] == "https://api.inferera.com/gemini"
        assert by_model["glm-4.6"]["litellm_provider"] == "openai"
        assert by_model["glm-4.6"]["api_base"] == "https://api.inferera.com/v1"
        # ADR-3：迁移时补齐历史常量注入，行为等价
        assert by_model["glm-4.6"]["extra_header_keys"] == ["APP-Code"]
        assert all(item["action"] == "create" for item in preview["items"])
        assert preview["skipped"] == []

    def test_preview_gemini_nothink_and_search_fall_back_to_openai(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(sqlite_session, "gemini-2.5-flash-nothink")
        _add_model_credential(sqlite_session, "gemini-2.5-flash-search")

        preview = service.preview_aihubmix_import(TENANT_ID)

        for item in preview["items"]:
            assert item["target"]["litellm_provider"] == "openai"
            assert item["target"]["api_base"] == "https://api.inferera.com/v1"

    def test_preview_custom_host_and_fqdn_normalization(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(
            sqlite_session, "glm-4.6", api_url="__custom__", api_url_custom="https://gateway.internal.com/"
        )

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert preview["items"][0]["target"]["api_base"] == "https://gateway.internal.com/v1"

    def test_provider_level_credential_resolves_models_from_references(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        credential = _add_provider_credential(sqlite_session)
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=TENANT_ID,
                model_type=ModelType.LLM.value,
                provider_name=AIHUBMIX_CANONICAL,
                model_name="glm-4.6",
            )
        )
        sqlite_session.add(
            ProviderModelSetting(
                tenant_id=TENANT_ID,
                provider_name=AIHUBMIX_CANONICAL,
                model_name="bge-m3",
                model_type=ModelType.TEXT_EMBEDDING,
                enabled=True,
            )
        )
        sqlite_session.add(
            Dataset(
                tenant_id=TENANT_ID,
                name="kb",
                created_by=TENANT_ID,
                embedding_model_provider=AIHUBMIX_CANONICAL,
                embedding_model="bge-m3-duped",
            )
        )
        sqlite_session.add(
            AgentConfigDraft(
                tenant_id=TENANT_ID,
                agent_id="00000000-0000-0000-0000-0000000000c3",
                draft_type="draft",
                config_snapshot=AgentSoulConfig(
                    model=AgentSoulModelConfig(
                        model_provider=AIHUBMIX_CANONICAL,
                        model="claude-sonnet-4-5",
                    )
                ),
            )
        )
        sqlite_session.flush()

        preview = service.preview_aihubmix_import(TENANT_ID)

        sources = {(item["source"]["model"], item["target"]["model_type"]) for item in preview["items"]}
        # 契约 wire 形态为下划线六值
        assert sources == {
            ("glm-4.6", "llm"),
            ("bge-m3", "text_embedding"),
            ("bge-m3-duped", "text_embedding"),
            ("claude-sonnet-4-5", "llm"),
        }
        assert all(item["source"]["credential_id"] == credential.id for item in preview["items"])

    def test_provider_level_credential_without_models_is_skipped(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_provider_credential(sqlite_session)

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert preview["items"] == []
        assert [s["reason"] for s in preview["skipped"]] == ["no_associated_model"]

    def test_missing_api_key_skipped(self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub):
        _add_model_credential(sqlite_session, "glm-4.6", api_key="")

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert [s["reason"] for s in preview["skipped"]] == ["missing_api_key"]

    def test_undecryptable_api_key_skipped(
        self, service: ModelConfigService, sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
    ):
        def _broken_decrypt(tenant_id, token):
            raise ValueError("rsa key mismatch")

        monkeypatch.setattr(svc_module, "decrypt_token", _broken_decrypt)
        _add_model_credential(sqlite_session, "glm-4.6")

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert [s["reason"] for s in preview["skipped"]] == ["missing_api_key"]

    def test_unsafe_endpoint_skipped(self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub):
        _add_model_credential(sqlite_session, "glm-4.6", api_url="__custom__", api_url_custom="http://169.254.169.254")

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert preview["items"] == []
        assert [s["reason"] for s in preview["skipped"]] == ["endpoint_unsafe"]

    def test_preview_never_leaks_secrets(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(sqlite_session, "glm-4.6")

        preview = service.preview_aihubmix_import(TENANT_ID)

        blob = json.dumps(preview)
        assert "sk-legacy" not in blob
        assert "enc:" not in blob
        assert "Dify2025" not in blob  # 只出键名，不出值

    def test_confirm_creates_entries_and_is_idempotent(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(sqlite_session, "glm-4.6")
        _add_model_credential(sqlite_session, "claude-sonnet-4-5")

        first = service.confirm_aihubmix_import(TENANT_ID, "acct-1")

        assert first["imported"] == 2
        assert first["reused"] == 0
        rows = {dto["name"]: dto for dto in first["items"]}
        assert set(rows) == {"aihubmix-glm-4.6", "aihubmix-claude-sonnet-4-5"}
        glm_row = sqlite_session.scalar(select(ModelConfig).where(ModelConfig.name == "aihubmix-glm-4.6"))
        assert glm_row is not None
        assert glm_row.litellm_provider == "openai"
        assert glm_row.api_base == "https://api.inferera.com/v1"
        assert glm_row.created_by == "acct-1"
        blob = json.loads(glm_row.encrypted_config)
        assert blob["api_key"] == "enc:sk-legacy"
        assert blob["extra_headers"]["APP-Code"] == "enc:Dify2025"

        second = service.confirm_aihubmix_import(TENANT_ID, "acct-1")
        assert second["imported"] == 0
        assert second["reused"] == 2
        assert second["items"] == []

    def test_confirm_reuses_existing_four_tuple(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        service.create(
            TENANT_ID,
            None,
            _payload(
                name="existing-glm",
                model="glm-4.6",
                api_base="https://api.inferera.com/v1",
            ),
        )
        _add_model_credential(sqlite_session, "glm-4.6")

        result = service.confirm_aihubmix_import(TENANT_ID, None)

        assert result["imported"] == 0
        assert result["reused"] == 1
        assert result["items"] == []

        preview = service.preview_aihubmix_import(TENANT_ID)
        assert preview["items"][0]["action"] == "reuse"

    def test_confirm_name_collision_gets_deterministic_suffix(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        # 同名但不同四元组的既有条目：导入不得覆盖，名称追加序号
        service.create(TENANT_ID, None, _payload(name="aihubmix-glm-4.6", model="glm-4.6", api_base=None))
        _add_model_credential(sqlite_session, "glm-4.6")

        result = service.confirm_aihubmix_import(TENANT_ID, None)

        assert result["imported"] == 1
        assert result["items"][0]["name"] == "aihubmix-glm-4.6-2"

    def test_duplicate_four_tuple_across_credentials_reuses_within_run(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        # 两条不同凭据、同一四元组：首条创建，后续按 reused 计数
        _add_model_credential(sqlite_session, "glm-4.6")
        _add_provider_credential(sqlite_session)
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=TENANT_ID,
                model_type=ModelType.LLM.value,
                provider_name=AIHUBMIX_CANONICAL,
                model_name="glm-4.6",
            )
        )
        sqlite_session.flush()

        result = service.confirm_aihubmix_import(TENANT_ID, None)

        assert result["imported"] == 1
        assert result["reused"] == 1

    def test_cross_tenant_credentials_not_enumerated(
        self, service: ModelConfigService, sqlite_session: Session, legacy_decrypt_stub
    ):
        _add_model_credential(sqlite_session, "glm-4.6", tenant=OTHER_TENANT)

        preview = service.preview_aihubmix_import(TENANT_ID)

        assert preview == {"items": [], "skipped": []}

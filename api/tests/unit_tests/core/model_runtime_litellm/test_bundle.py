"""bundle.py 单测：配置库入口解析（ADR-5/7）与 bundle 装配（SSRf 二次复验、wrapper 接线）。"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import Mock

import pytest

from core.model_runtime_litellm.bundle import build_model_config_bundle, resolve_model_config_row
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.errors.invoke import InvokeBadRequestError
from graphon.model_runtime.model_providers.base.ai_model import AIModel
from graphon.model_runtime.model_providers.base.large_language_model import LargeLanguageModel
from graphon.model_runtime.model_providers.base.rerank_model import RerankModel
from graphon.model_runtime.model_providers.base.speech2text_model import Speech2TextModel
from graphon.model_runtime.model_providers.base.text_embedding_model import TextEmbeddingModel
from models.model_config import ModelConfig
from models.provider import ProviderType

TENANT = "tenant-1"


def _row(
    *,
    id: str,
    name: str = "glm-prod",
    litellm_provider: str = "openai",
    model_type: str = "llm",
    model: str = "GLM-5.2",
    api_base: str | None = "https://gateway.example/v1",
    is_active: bool = True,
    encrypted_config: dict[str, Any] | None = None,
) -> ModelConfig:
    row = ModelConfig(
        tenant_id=TENANT,
        name=name,
        litellm_provider=litellm_provider,
        model_type=model_type,
        model=model,
        api_base=api_base,
        encrypted_config=json.dumps(encrypted_config or {"api_key": "PlainKey", "extra_headers": {}}),
        is_active=is_active,
        default_model_parameters=None,
        model_info=None,
    )
    row.id = id
    return row


@pytest.fixture(autouse=True)
def _stub_decrypt(monkeypatch: pytest.MonkeyPatch):
    from core.model_config import encryption

    def fake_decrypt(tenant_id, encrypted_config):
        raw = json.loads(encrypted_config)
        if raw.get("api_key") == "boom":
            raise ValueError("bad ciphertext")
        secrets = Mock()
        secrets.api_key = raw["api_key"]
        secrets.extra_headers = raw.get("extra_headers") or {}
        return secrets

    monkeypatch.setattr(encryption, "decrypt_model_config", fake_decrypt)


class TestResolveModelConfigRow:
    def test_non_whitelist_provider_returns_none(self, sqlite_session) -> None:
        sqlite_session.add(_row(id="cfg-a", litellm_provider="legacy-plugin"))
        sqlite_session.flush()

        assert (
            resolve_model_config_row(
                sqlite_session,
                tenant_id=TENANT,
                litellm_provider="legacy-plugin",
                model_type=ModelType.LLM,
                model="GLM-5.2",
            )
            is None
        )

    def test_name_exact_match_wins(self, sqlite_session) -> None:
        primary = _row(id="cfg-a", name="GLM-5.2")  # name 精确命中
        other = _row(id="cfg-b", name="glm-backup", model="GLM-5.2")
        sqlite_session.add_all([primary, other])
        sqlite_session.flush()

        row = resolve_model_config_row(
            sqlite_session, tenant_id=TENANT, litellm_provider="openai", model_type=ModelType.LLM, model="GLM-5.2"
        )

        assert row is not None
        assert row.id == "cfg-a"

    def test_model_column_unique_match(self, sqlite_session) -> None:
        sqlite_session.add(_row(id="cfg-a", name="prod", model="GLM-5.2"))
        sqlite_session.flush()

        row = resolve_model_config_row(
            sqlite_session, tenant_id=TENANT, litellm_provider="openai", model_type=ModelType.LLM, model="GLM-5.2"
        )

        assert row is not None
        assert row.id == "cfg-a"

    def test_multiple_model_matches_fall_back(self, sqlite_session) -> None:
        sqlite_session.add_all(
            [
                _row(id="cfg-a", name="one", model="GLM-5.2"),
                _row(id="cfg-b", name="two", model="GLM-5.2"),
            ]
        )
        sqlite_session.flush()

        assert (
            resolve_model_config_row(
                sqlite_session,
                tenant_id=TENANT,
                litellm_provider="openai",
                model_type=ModelType.LLM,
                model="GLM-5.2",
            )
            is None
        )

    def test_inactive_and_tenant_isolation(self, sqlite_session) -> None:
        inactive = _row(id="cfg-a", is_active=False)
        other_tenant = _row(id="cfg-b")
        other_tenant.tenant_id = "tenant-2"
        sqlite_session.add_all([inactive, other_tenant])
        sqlite_session.flush()

        assert (
            resolve_model_config_row(
                sqlite_session,
                tenant_id=TENANT,
                litellm_provider="openai",
                model_type=ModelType.LLM,
                model="GLM-5.2",
            )
            is None
        )

    def test_model_type_mismatch_misses(self, sqlite_session) -> None:
        sqlite_session.add(_row(id="cfg-a", model_type="text_embedding"))
        sqlite_session.flush()

        assert (
            resolve_model_config_row(
                sqlite_session,
                tenant_id=TENANT,
                litellm_provider="openai",
                model_type=ModelType.LLM,
                model="GLM-5.2",
            )
            is None
        )


@pytest.fixture(autouse=True)
def _stub_ssrf_client(monkeypatch: pytest.MonkeyPatch):
    import core.model_runtime_litellm.bundle as bundle_module

    monkeypatch.setattr(bundle_module, "shared_ssrf_sync_client", lambda: Mock(name="ssrf-client"))


class TestBuildBundle:
    @pytest.mark.parametrize(
        ("model_type", "wrapper"),
        [
            (ModelType.LLM, LargeLanguageModel),
            (ModelType.TEXT_EMBEDDING, TextEmbeddingModel),
            (ModelType.RERANK, RerankModel),
            (ModelType.SPEECH2TEXT, Speech2TextModel),
        ],
    )
    def test_wrapper_matches_model_type(self, model_type: ModelType, wrapper: type[AIModel]) -> None:
        row = _row(id="cfg-a", model_type=model_type.value)

        bundle, credentials = build_model_config_bundle(row=row)

        assert isinstance(bundle.model_type_instance, wrapper)
        assert bundle.model_type_instance.model_type == model_type
        assert bundle.configuration.tenant_id == TENANT
        assert bundle.configuration.provider.provider == "openai"
        assert bundle.configuration.using_provider_type is ProviderType.CUSTOM
        assert bundle.configuration.model_settings is None
        assert bundle.configuration.get_current_credentials(model_type=model_type, model="m") is None
        assert credentials["api_key"] == "PlainKey"
        assert credentials["api_base"] == "https://gateway.example/v1"
        assert credentials["extra_headers"] == {}

    def test_extra_headers_from_secrets(self) -> None:
        row = _row(id="cfg-a", encrypted_config={"api_key": "K", "extra_headers": {"APP-Code": "Dify2025"}})

        bundle, credentials = build_model_config_bundle(row=row)

        assert bundle.resolved.extra_headers == {"APP-Code": "Dify2025"}
        assert credentials["extra_headers"] == {"APP-Code": "Dify2025"}

    def test_missing_api_base_is_ok(self) -> None:
        row = _row(id="cfg-a", api_base=None)

        bundle, credentials = build_model_config_bundle(row=row)

        assert bundle.resolved.api_base is None
        assert credentials["api_base"] is None

    def test_unsafe_api_base_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from core.tools.errors import ToolSSRFError

        row = _row(id="cfg-a", api_base="http://10.0.0.7:11434/v1")
        with pytest.raises(ToolSSRFError):
            build_model_config_bundle(row=row)

    def test_api_base_without_proxy_fails_closed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import core.model_runtime_litellm.bundle as bundle_module

        monkeypatch.setattr(bundle_module, "shared_ssrf_sync_client", lambda: None)
        monkeypatch.setattr(
            bundle_module, "require_proxy_for_custom_endpoint", Mock(side_effect=InvokeBadRequestError("no proxy"))
        )

        row = _row(id="cfg-a")
        with pytest.raises(InvokeBadRequestError):
            build_model_config_bundle(row=row)

    def test_undecryptable_row_raises(self) -> None:
        row = _row(id="cfg-a", encrypted_config={"api_key": "boom"})

        with pytest.raises(ValueError, match="bad ciphertext"):
            build_model_config_bundle(row=row)

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import redis
from pytest_mock import MockerFixture

from core.entities.provider_entities import ModelLoadBalancingConfiguration
from core.model_manager import LBModelManager, ModelManager
from extensions.ext_redis import redis_client
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.model_providers.base.large_language_model import LargeLanguageModel
from models.model_config import ModelConfig
from models.provider import ProviderType, TenantDefaultModel


@pytest.fixture
def lb_model_manager():
    load_balancing_configs = [
        ModelLoadBalancingConfiguration(id="id1", name="__inherit__", credentials={}),
        ModelLoadBalancingConfiguration(id="id2", name="first", credentials={"openai_api_key": "fake_key"}),
        ModelLoadBalancingConfiguration(id="id3", name="second", credentials={"openai_api_key": "fake_key"}),
    ]

    lb_model_manager = LBModelManager(
        tenant_id="tenant_id",
        provider="openai",
        model_type=ModelType.LLM,
        model="gpt-4",
        load_balancing_configs=load_balancing_configs,
        managed_credentials={"openai_api_key": "fake_key"},
    )

    lb_model_manager.cooldown = MagicMock(return_value=None)

    def is_cooldown(config: ModelLoadBalancingConfiguration):
        if config.id == "id1":
            return True

        return False

    lb_model_manager.in_cooldown = MagicMock(side_effect=is_cooldown)

    return lb_model_manager


def test_model_manager_with_cache_enabled_reuses_stored_credentials():
    """With ``enable_credentials_cache=True``, later calls for the same key return cached creds."""
    provider_manager = MagicMock()
    bundle = MagicMock()
    bundle.configuration.provider.provider = "openai"
    bundle.configuration.tenant_id = "tenant-1"
    bundle.configuration.model_settings = []
    bundle.model_type_instance.model_type = ModelType.LLM
    get_creds = MagicMock(return_value={"api_key": "first"})
    bundle.configuration.get_current_credentials = get_creds
    provider_manager.get_provider_model_bundle.return_value = bundle

    manager = ModelManager(provider_manager, enable_credentials_cache=True)
    first = manager.get_model_instance("tenant-1", "openai", ModelType.LLM, "gpt-4")
    assert first.credentials == {"api_key": "first"}
    get_creds.assert_called_once()

    get_creds.return_value = {"api_key": "second"}
    second = manager.get_model_instance("tenant-1", "openai", ModelType.LLM, "gpt-4")
    assert second.credentials == {"api_key": "first"}
    get_creds.assert_called_once()


def test_lb_model_manager_fetch_next(mocker: MockerFixture, lb_model_manager: LBModelManager):
    # initialize redis client
    redis_client.initialize(redis.Redis())

    assert len(lb_model_manager._load_balancing_configs) == 3

    config1 = lb_model_manager._load_balancing_configs[0]
    config2 = lb_model_manager._load_balancing_configs[1]
    config3 = lb_model_manager._load_balancing_configs[2]

    assert lb_model_manager.in_cooldown(config1) is True
    assert lb_model_manager.in_cooldown(config2) is False
    assert lb_model_manager.in_cooldown(config3) is False

    start_index = 0

    def incr(key):
        nonlocal start_index
        start_index += 1
        return start_index

    with (
        patch.object(redis_client, "incr", side_effect=incr),
        patch.object(redis_client, "set", return_value=None),
        patch.object(redis_client, "expire", return_value=None),
    ):
        config = lb_model_manager.fetch_next()
        assert config == config2

        config = lb_model_manager.fetch_next()
        assert config == config3


class TestConfigLibraryDispatch:
    """3.2 入口分流（ADR-5/7）：配置库命中 → 纯 ModelInstance；未命中 → 旧 ProviderManager 路径。"""

    TENANT = "00000000-0000-0000-0000-0000000000a1"

    @pytest.fixture(autouse=True)
    def _stub_decrypt(self, monkeypatch: pytest.MonkeyPatch):
        from core.model_config import encryption

        monkeypatch.setattr(
            encryption,
            "decrypt_model_config",
            lambda tenant_id, blob: encryption.ModelConfigSecrets(
                api_key=json.loads(blob)["api_key"].removeprefix("enc:"),
                extra_headers={k: v.removeprefix("enc:") for k, v in json.loads(blob).get("extra_headers", {}).items()},
            ),
        )

    def _persist_config(
        self,
        sqlite_session,
        *,
        name: str = "glm-prod",
        model: str = "GLM-5.2",
        litellm_provider: str = "openai",
        model_type: str = "llm",
    ):
        row = ModelConfig(
            tenant_id=self.TENANT,
            name=name,
            model_type=model_type,
            litellm_provider=litellm_provider,
            model=model,
            api_base=None,
            encrypted_config=json.dumps({"api_key": "enc:sk-live", "extra_headers": {}}),
            is_active=True,
            default_model_parameters=None,
            model_info=None,
        )
        sqlite_session.add(row)
        sqlite_session.commit()
        return row

    def test_hit_builds_config_bundle_instance(self, sqlite_session) -> None:
        self._persist_config(sqlite_session)
        provider_manager = MagicMock()
        manager = ModelManager(provider_manager)

        instance = manager.get_model_instance(self.TENANT, "openai", ModelType.LLM, "GLM-5.2")

        provider_manager.get_provider_model_bundle.assert_not_called()
        assert isinstance(instance.model_type_instance, LargeLanguageModel)
        assert instance.model_type_instance.provider == "openai"
        assert instance.model_name == "GLM-5.2"
        assert instance.credentials["api_key"] == "sk-live"
        assert instance.provider_model_bundle.configuration.using_provider_type is ProviderType.CUSTOM
        assert instance.load_balancing_manager is None

    def test_name_exact_match_resolves(self, sqlite_session) -> None:
        self._persist_config(sqlite_session, name="alias-prod", model="GLM-5.2")
        provider_manager = MagicMock()
        manager = ModelManager(provider_manager)

        instance = manager.get_model_instance(self.TENANT, "openai", ModelType.LLM, "alias-prod")

        assert instance.model_name == "GLM-5.2"

    def test_miss_falls_back_to_provider_manager(self, sqlite_session) -> None:
        provider_manager = MagicMock()
        bundle = MagicMock()
        bundle.configuration.provider.provider = "legacy-plugin"
        bundle.configuration.tenant_id = self.TENANT
        bundle.configuration.model_settings = []
        bundle.model_type_instance.model_type = ModelType.LLM
        bundle.configuration.get_current_credentials = MagicMock(return_value={"api_key": "legacy"})
        provider_manager.get_provider_model_bundle.return_value = bundle
        manager = ModelManager(provider_manager)

        instance = manager.get_model_instance(self.TENANT, "legacy-plugin", ModelType.LLM, "gpt-4")

        provider_manager.get_provider_model_bundle.assert_called_once()
        assert instance.credentials == {"api_key": "legacy"}

    def test_ambiguous_multi_match_falls_back(self, sqlite_session) -> None:
        self._persist_config(sqlite_session, name="one", model="GLM-5.2")
        self._persist_config(sqlite_session, name="two", model="GLM-5.2")
        provider_manager = MagicMock()
        bundle = MagicMock()
        bundle.configuration.provider.provider = "openai"
        bundle.configuration.tenant_id = self.TENANT
        bundle.configuration.model_settings = []
        bundle.model_type_instance.model_type = ModelType.LLM
        bundle.configuration.get_current_credentials = MagicMock(return_value={"api_key": "legacy"})
        provider_manager.get_provider_model_bundle.return_value = bundle
        manager = ModelManager(provider_manager)

        manager.get_model_instance(self.TENANT, "openai", ModelType.LLM, "GLM-5.2")

        provider_manager.get_provider_model_bundle.assert_called_once()

    def test_default_model_redirects_through_config_library(self, sqlite_session) -> None:
        self._persist_config(sqlite_session, name="glm-prod", model="GLM-5.2")
        provider_manager = MagicMock()
        provider_manager.get_default_model.return_value = SimpleNamespace(
            provider=SimpleNamespace(provider="openai"),
            model="glm-prod",
            model_type=ModelType.LLM,
        )
        manager = ModelManager(provider_manager)

        instance = manager.get_default_model_instance(self.TENANT, ModelType.LLM)

        provider_manager.get_provider_model_bundle.assert_not_called()
        assert isinstance(instance.model_type_instance, LargeLanguageModel)
        assert instance.model_name == "GLM-5.2"

    def test_default_model_instance_bypasses_legacy_provider_manager(self, sqlite_session) -> None:
        """ADR-7 消费侧：tenant_default_models 指向配置库条目时，真实 ProviderManager
        会在 graphon provider 工厂炸 `Invalid provider: openai`，必须先于旧路径分流。"""
        self._persist_config(sqlite_session, name="glm-prod", model="GLM-5.2")
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=self.TENANT,
                provider_name="openai",
                model_name="glm-prod",
                model_type=ModelType.LLM,
            )
        )
        sqlite_session.commit()
        provider_manager = MagicMock()
        provider_manager.get_default_model.side_effect = ValueError("Invalid provider: openai")
        manager = ModelManager(provider_manager)

        instance = manager.get_default_model_instance(self.TENANT, ModelType.LLM)

        provider_manager.get_default_model.assert_not_called()
        provider_manager.get_provider_model_bundle.assert_not_called()
        assert isinstance(instance.model_type_instance, LargeLanguageModel)
        assert instance.model_name == "GLM-5.2"
        assert instance.credentials["api_key"] == "sk-live"

    def test_default_model_instance_legacy_default_still_uses_provider_manager(self, sqlite_session) -> None:
        """默认行指向旧插件 provider：配置库不截胡，维持 ProviderManager 旧路径。"""
        sqlite_session.add(
            TenantDefaultModel(
                tenant_id=self.TENANT,
                provider_name="langgenius/openai/openai",
                model_name="gpt-4o",
                model_type=ModelType.LLM,
            )
        )
        sqlite_session.commit()
        provider_manager = MagicMock()
        provider_manager.get_default_model.return_value = SimpleNamespace(
            provider=SimpleNamespace(provider="langgenius/openai/openai"),
            model="gpt-4o",
            model_type=ModelType.LLM,
        )
        bundle = MagicMock()
        bundle.configuration.provider.provider = "langgenius/openai/openai"
        bundle.configuration.tenant_id = self.TENANT
        bundle.configuration.model_settings = []
        bundle.model_type_instance.model_type = ModelType.LLM
        bundle.configuration.get_current_credentials = MagicMock(return_value={"api_key": "legacy"})
        provider_manager.get_provider_model_bundle.return_value = bundle
        manager = ModelManager(provider_manager)

        instance = manager.get_default_model_instance(self.TENANT, ModelType.LLM)

        provider_manager.get_default_model.assert_called_once()
        provider_manager.get_provider_model_bundle.assert_called_once()
        assert instance.credentials == {"api_key": "legacy"}

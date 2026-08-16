from types import SimpleNamespace

import pytest

from core.agent_sdk.credentials import (
    ANTHROPIC_PROVIDER_KEY,
    AnthropicRuntimeCredentials,
    get_anthropic_api_key,
    get_anthropic_runtime_credentials,
)
from core.agent_sdk.exceptions import CredentialNotFoundError


class FakeProviderModel:
    def __init__(self) -> None:
        self.raise_for_status_called = False

    def raise_for_status(self) -> None:
        self.raise_for_status_called = True


def test_get_anthropic_api_key_prefers_provider_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            assert tenant_id == "tenant-1"
            return {
                ANTHROPIC_PROVIDER_KEY: SimpleNamespace(
                    credentials={"anthropic_api_key": "sk-provider"}
                )
            }

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-provider"


def test_get_anthropic_api_key_reads_dify_provider_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            assert tenant_id == "tenant-1"
            return {
                ANTHROPIC_PROVIDER_KEY: SimpleNamespace(
                    custom_configuration=SimpleNamespace(
                        provider=SimpleNamespace(credentials={"anthropic_api_key": "sk-provider"})
                    )
                )
            }

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-provider"


def test_get_anthropic_api_key_builds_provider_manager_with_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def __init__(self, model_runtime):
            assert model_runtime == "runtime-1"

        def get_configurations(self, tenant_id: str):
            assert tenant_id == "tenant-1"
            return {
                ANTHROPIC_PROVIDER_KEY: SimpleNamespace(
                    credentials={"anthropic_api_key": "sk-provider"}
                )
            }

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setattr(
        "core.agent_sdk.credentials.create_plugin_model_assembly",
        lambda tenant_id: SimpleNamespace(model_runtime="runtime-1"),
        raising=False,
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-provider"


def test_get_anthropic_api_key_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    assert get_anthropic_api_key("tenant-1") == "sk-env"


def test_get_anthropic_api_key_raises_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(CredentialNotFoundError, match="tenant-1"):
        get_anthropic_api_key("tenant-1")


def test_get_anthropic_runtime_credentials_reads_model_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_model = FakeProviderModel()

    class FakeProviderConfiguration:
        def get_provider_model(self, *, model_type, model):
            assert model == "claude-opus-5"
            return provider_model

        def get_current_credentials(self, *, model_type, model):
            assert model == "claude-opus-5"
            return {
                "anthropic_api_key": " sk-provider ",
                "anthropic_api_url": " https://api.example.com ",
            }

    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            assert tenant_id == "tenant-1"
            return {ANTHROPIC_PROVIDER_KEY: FakeProviderConfiguration()}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")

    credentials = get_anthropic_runtime_credentials(
        tenant_id="tenant-1",
        provider=ANTHROPIC_PROVIDER_KEY,
        model="claude-opus-5",
    )

    assert credentials == AnthropicRuntimeCredentials(
        api_key="sk-provider",
        api_url="https://api.example.com",
    )
    assert provider_model.raise_for_status_called is True


def test_get_anthropic_runtime_credentials_falls_back_to_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.example.com")

    assert get_anthropic_runtime_credentials(
        tenant_id="tenant-1",
        provider=ANTHROPIC_PROVIDER_KEY,
        model="claude-opus-5",
    ) == AnthropicRuntimeCredentials(api_key="sk-env", api_url="https://api.example.com")


def test_get_anthropic_runtime_credentials_rejects_non_anthropic_provider() -> None:
    with pytest.raises(CredentialNotFoundError, match="only supports Anthropic"):
        get_anthropic_runtime_credentials(
            tenant_id="tenant-1",
            provider="langgenius/openai/openai",
            model="gpt-4o",
        )

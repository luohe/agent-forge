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
            return {ANTHROPIC_PROVIDER_KEY: SimpleNamespace(credentials={"anthropic_api_key": "sk-provider"})}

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
            return {ANTHROPIC_PROVIDER_KEY: SimpleNamespace(credentials={"anthropic_api_key": "sk-provider"})}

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


def test_get_anthropic_runtime_credentials_reads_compatible_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """A plugin provider with a custom endpoint resolves to a bearer auth_token."""

    class FakeProviderConfiguration:
        def get_provider_model(self, *, model_type, model):
            return FakeProviderModel()

        def get_current_credentials(self, *, model_type, model):
            assert model == "Claude-Opus-4.8-joybuilder"
            return {
                "endpoint_url": "http://llm-gw.jd.local/anthropic",
                "api_key": "363dd94f-token",
            }

    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {"yanalialiuk/atomic_chat/atomic_chat": FakeProviderConfiguration()}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    credentials = get_anthropic_runtime_credentials(
        tenant_id="tenant-1",
        provider="yanalialiuk/atomic_chat/atomic_chat",
        model="Claude-Opus-4.8-joybuilder",
    )

    assert credentials == AnthropicRuntimeCredentials(
        auth_token="363dd94f-token",
        api_url="http://llm-gw.jd.local/anthropic",
    )
    assert credentials.api_key is None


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


def test_get_anthropic_runtime_credentials_accepts_non_anthropic_named_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-anthropic-named provider is no longer rejected outright: its endpoint
    and secret are resolved as a compatible gateway (bearer token)."""

    class FakeProviderConfiguration:
        def get_provider_model(self, *, model_type, model):
            return FakeProviderModel()

        def get_current_credentials(self, *, model_type, model):
            return {"base_url": "https://gw.example.com", "auth_token": "bearer-xyz"}

    class FakeProviderManager:
        def get_configurations(self, tenant_id: str):
            return {"some/custom/provider": FakeProviderConfiguration()}

    monkeypatch.setattr("core.agent_sdk.credentials.ProviderManager", FakeProviderManager)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    credentials = get_anthropic_runtime_credentials(
        tenant_id="tenant-1",
        provider="some/custom/provider",
        model="whatever",
    )

    assert credentials == AnthropicRuntimeCredentials(
        auth_token="bearer-xyz",
        api_url="https://gw.example.com",
    )

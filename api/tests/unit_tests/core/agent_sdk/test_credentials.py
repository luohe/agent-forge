from types import SimpleNamespace

import pytest

from core.agent_sdk.credentials import ANTHROPIC_PROVIDER_KEY, get_anthropic_api_key
from core.agent_sdk.exceptions import CredentialNotFoundError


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

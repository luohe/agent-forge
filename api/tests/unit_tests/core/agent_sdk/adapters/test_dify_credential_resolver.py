import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.agent_sdk.adapters.dify_credential_resolver import (
    DifyCredentialResolver,
    ProviderCredentialUnavailable,
    RuntimeCredentials,
)
from core.agent_sdk.application.contracts import TrustedSessionContext
from core.entities.provider_configuration import ProviderConfiguration
from core.entities.provider_entities import (
    CustomConfiguration,
    CustomProviderConfiguration,
    ModelSettings,
    SystemConfiguration,
)
from graphon.model_runtime.entities.common_entities import I18nObject
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.entities.provider_entities import ConfigurateMethod, ProviderEntity
from models.provider import ProviderType


def trusted_scope(tenant_id: str = "tenant-a") -> TrustedSessionContext:
    return TrustedSessionContext(
        session_id="session-a",
        sdk_session_id=None,
        tenant_id=tenant_id,
        owner_type="account",
        owner_id="owner-a",
        agent_id="agent-a",
        app_id="app-a",
        storage_prefix="server-owned",
    )


def provider_configuration(
    credentials,
    *,
    enabled: bool = True,
    credential_id: str | None = "credential-1",
) -> ProviderConfiguration:
    provider = ProviderEntity(
        provider="langgenius/anthropic/anthropic",
        label=I18nObject(en_US="Anthropic"),
        supported_model_types=[ModelType.LLM],
        configurate_methods=[ConfigurateMethod.PREDEFINED_MODEL],
    )
    with patch("core.entities.provider_configuration.original_provider_configurate_methods", {}):
        return ProviderConfiguration(
            tenant_id="tenant-a",
            provider=provider,
            preferred_provider_type=ProviderType.CUSTOM,
            using_provider_type=ProviderType.CUSTOM,
            system_configuration=SystemConfiguration(enabled=False),
            custom_configuration=CustomConfiguration(
                provider=CustomProviderConfiguration(
                    credentials=credentials,
                    current_credential_id=credential_id,
                )
            ),
            model_settings=[ModelSettings(model="claude-sonnet", model_type=ModelType.LLM, enabled=enabled)],
        )


def resolver(provider: ProviderConfiguration, *, validator=lambda _: None):
    manager = SimpleNamespace(get_configurations=lambda tenant_id: {"langgenius/anthropic/anthropic": provider})
    return DifyCredentialResolver(
        lambda tenant_id: manager,
        scope_validator=validator,
        model="claude-sonnet",
    )


@pytest.mark.anyio
async def test_real_provider_configuration_runs_policy_and_returns_current_credentials() -> None:
    provider = provider_configuration(
        {
            "anthropic_api_key": " tenant-key ",
            "anthropic_api_url": " https://tenant.example/api ",
        }
    )
    with patch("core.helper.credential_utils.runtime_check_credential_policy_compliance") as policy:
        assert await resolver(provider).resolve(trusted_scope()) == RuntimeCredentials(
            api_key="tenant-key", base_url="https://tenant.example/api"
        )

    policy.assert_called_once()
    assert policy.call_args.kwargs["credential_id"] == "credential-1"


def test_resolver_requires_non_empty_model() -> None:
    with pytest.raises(ValueError, match="model is required"):
        DifyCredentialResolver(lambda _: object(), scope_validator=lambda _: None, model=" ")


@pytest.mark.anyio
async def test_real_provider_configuration_enforces_disabled_model() -> None:
    provider = provider_configuration({"anthropic_api_key": "key"}, enabled=False)

    with pytest.raises(ValueError, match="disabled"):
        await resolver(provider).resolve(trusted_scope())


@pytest.mark.anyio
async def test_no_current_credentials_fails_closed_without_raw_adapter_fallback() -> None:
    provider = provider_configuration({}, credential_id=None)

    with pytest.raises(ProviderCredentialUnavailable):
        await resolver(provider).resolve(trusted_scope())


@pytest.mark.anyio
async def test_credentials_never_use_process_fallback(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "global-key")
    manager = SimpleNamespace(get_configurations=lambda tenant_id: {})
    missing = DifyCredentialResolver(
        lambda tenant_id: manager,
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    with pytest.raises(ProviderCredentialUnavailable):
        await missing.resolve(trusted_scope())


@pytest.mark.anyio
async def test_context_tenant_revalidates_and_logs_are_redacted(caplog) -> None:
    validations: list[str] = []
    provider = provider_configuration({"anthropic_api_key": "secret-provider-key"})
    caplog.set_level(logging.DEBUG)

    with patch("core.helper.credential_utils.runtime_check_credential_policy_compliance"):
        credentials = await resolver(provider, validator=lambda context: validations.append(context.tenant_id)).resolve(
            trusted_scope("tenant-z")
        )

    assert credentials.api_key == "secret-provider-key"
    assert validations == ["tenant-z"] * 3
    assert "secret-provider-key" not in caplog.text

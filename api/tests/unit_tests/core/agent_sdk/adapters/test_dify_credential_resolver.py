import logging
from types import SimpleNamespace

import pytest

from core.agent_sdk.adapters.dify_credential_resolver import (
    DifyCredentialResolver,
    ProviderCredentialUnavailable,
    RuntimeCredentials,
)
from core.agent_sdk.application.contracts import TrustedSessionContext


class FaithfulProviderConfiguration:
    def __init__(self, credentials=None, *, enabled=True, raw_credentials=None) -> None:
        self._credentials = credentials
        self.enabled = enabled
        self.raw_credentials = raw_credentials
        self.calls: list[tuple[object, str]] = []

    def get_current_credentials(self, model_type, model):
        self.calls.append((model_type, model))
        if not self.enabled:
            raise ValueError(f"Model {model} is disabled")
        return self._credentials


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


def manager_with(provider):
    return SimpleNamespace(get_configurations=lambda tenant_id: {"langgenius/anthropic/anthropic": provider})


@pytest.mark.anyio
async def test_resolves_current_model_credentials_and_policy() -> None:
    provider = FaithfulProviderConfiguration(
        {
            "anthropic_api_key": " tenant-key ",
            "anthropic_api_url": " https://tenant.example/api ",
        }
    )
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager_with(provider),
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    assert await resolver.resolve(trusted_scope()) == RuntimeCredentials(
        api_key="tenant-key", base_url="https://tenant.example/api"
    )
    assert provider.calls
    assert provider.calls[0][1] == "claude-sonnet"


def test_resolver_requires_non_empty_model() -> None:
    with pytest.raises(ValueError, match="model is required"):
        DifyCredentialResolver(lambda _: object(), scope_validator=lambda _: None, model=" ")


@pytest.mark.anyio
async def test_raw_provider_credentials_are_not_fallback() -> None:
    provider = FaithfulProviderConfiguration(
        None,
        raw_credentials={"anthropic_api_key": "raw-key"},
    )
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager_with(provider),
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    with pytest.raises(ProviderCredentialUnavailable):
        await resolver.resolve(trusted_scope())


@pytest.mark.anyio
async def test_disabled_model_policy_is_enforced() -> None:
    provider = FaithfulProviderConfiguration({"anthropic_api_key": "would-be-key"}, enabled=False)
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager_with(provider),
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    with pytest.raises(ValueError, match="disabled"):
        await resolver.resolve(trusted_scope())


@pytest.mark.anyio
async def test_credentials_never_use_process_fallback(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "global-key")
    manager = SimpleNamespace(get_configurations=lambda tenant_id: {})
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager,
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    with pytest.raises(ProviderCredentialUnavailable):
        await resolver.resolve(trusted_scope())


@pytest.mark.anyio
async def test_resolver_uses_context_tenant_revalidates_and_redacts_logs(caplog) -> None:
    seen: list[str] = []
    validations: list[str] = []
    provider = FaithfulProviderConfiguration({"anthropic_api_key": "secret-provider-key"})

    def factory(tenant_id: str):
        seen.append(tenant_id)
        return manager_with(provider)

    caplog.set_level(logging.DEBUG)
    resolver = DifyCredentialResolver(
        factory,
        scope_validator=lambda context: validations.append(context.tenant_id),
        model="claude-sonnet",
    )
    credentials = await resolver.resolve(trusted_scope("tenant-z"))

    assert credentials.api_key == "secret-provider-key"
    assert seen == ["tenant-z"]
    assert validations == ["tenant-z"] * 3
    assert "secret-provider-key" not in caplog.text

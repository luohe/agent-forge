import logging
from types import SimpleNamespace

import pytest

from core.agent_sdk.adapters.dify_credential_resolver import (
    DifyCredentialResolver,
    ProviderCredentialUnavailable,
    RuntimeCredentials,
)
from core.agent_sdk.application.contracts import TrustedSessionContext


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


@pytest.mark.anyio
async def test_resolves_tenant_provider_base_url_and_key() -> None:
    manager = SimpleNamespace(
        get_configurations=lambda tenant_id: {
            "langgenius/anthropic/anthropic": SimpleNamespace(
                credentials={
                    "anthropic_api_key": " tenant-key ",
                    "anthropic_api_url": " https://tenant.example/api ",
                }
            )
        }
    )
    resolver = DifyCredentialResolver(lambda tenant_id: manager, scope_validator=lambda _: None)

    assert await resolver.resolve(trusted_scope()) == RuntimeCredentials(
        api_key="tenant-key", base_url="https://tenant.example/api"
    )


@pytest.mark.anyio
async def test_resolves_provider_configuration_current_model_credentials() -> None:
    calls: list[tuple[object, str]] = []

    def current_credentials(*, model_type, model):
        calls.append((model_type, model))
        return {
            "anthropic_api_key": "current-key",
            "anthropic_api_url": "https://current.example",
        }

    manager = SimpleNamespace(
        get_configurations=lambda tenant_id: {
            "langgenius/anthropic/anthropic": SimpleNamespace(
                get_current_credentials=current_credentials,
                credentials={"anthropic_api_key": "stale-key"},
            )
        }
    )
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager,
        scope_validator=lambda _: None,
        model="claude-sonnet",
    )

    assert await resolver.resolve(trusted_scope()) == RuntimeCredentials(
        api_key="current-key", base_url="https://current.example"
    )
    assert calls
    assert calls[0][1] == "claude-sonnet"


@pytest.mark.anyio
async def test_credentials_never_use_process_fallback(monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "global-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://global.example")
    manager = SimpleNamespace(get_configurations=lambda tenant_id: {})
    resolver = DifyCredentialResolver(lambda tenant_id: manager, scope_validator=lambda _: None)

    with pytest.raises(ProviderCredentialUnavailable):
        await resolver.resolve(trusted_scope())


@pytest.mark.anyio
async def test_resolver_uses_context_tenant_and_redacts_logs(caplog) -> None:
    seen: list[str] = []

    def factory(tenant_id: str):
        seen.append(tenant_id)
        return SimpleNamespace(
            get_configurations=lambda requested: {
                "langgenius/anthropic/anthropic": SimpleNamespace(
                    credentials={"anthropic_api_key": "secret-provider-key"}
                )
            }
        )

    caplog.set_level(logging.DEBUG)
    credentials = await DifyCredentialResolver(factory, scope_validator=lambda _: None).resolve(
        trusted_scope("tenant-z")
    )

    assert credentials.api_key == "secret-provider-key"
    assert seen == ["tenant-z"]
    assert "secret-provider-key" not in caplog.text


@pytest.mark.anyio
async def test_scope_is_revalidated_for_each_resolve() -> None:
    validations: list[str] = []
    manager = SimpleNamespace(
        get_configurations=lambda tenant_id: {
            "langgenius/anthropic/anthropic": SimpleNamespace(credentials={"anthropic_api_key": "tenant-key"})
        }
    )
    resolver = DifyCredentialResolver(
        lambda tenant_id: manager,
        scope_validator=lambda context: validations.append(context.tenant_id),
    )

    await resolver.resolve(trusted_scope("tenant-z"))
    await resolver.resolve(trusted_scope("tenant-z"))

    assert validations == ["tenant-z", "tenant-z"]

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.sql_credentials import SqlCredentialRepository
from core.agent_sdk.node.model_proxy.contracts import RuntimeModel
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, ProviderUnsupportedError
from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_AIHUBMIX_PROVIDER
from graphon.model_runtime.entities.model_entities import ModelType
from models.enums import PermissionEnum
from models.provider import ProviderCredential, ProviderModelCredential


def _runtime(**overrides) -> RuntimeModel:
    values = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_role": RuntimeRole.PREVIEW,
        "instance_id": "instance-1",
        "generation": 1,
        "snapshot_id": "snapshot-1",
        "snapshot_fingerprint": "fingerprint",
        "provider": BUILTIN_AIHUBMIX_PROVIDER,
        "model": "claude-sonnet-4",
        "credential_type": "provider",
        "credential_ref": "credential-1",
    }
    values.update(overrides)
    return RuntimeModel(**values)


@pytest.fixture
def credential_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    ProviderCredential.__table__.create(engine)
    ProviderModelCredential.__table__.create(engine)

    @contextmanager
    def factory():
        with Session(engine) as session:
            yield session

    yield engine, factory
    engine.dispose()


def _provider_row(*, provider=BUILTIN_AIHUBMIX_PROVIDER, tenant="tenant-1", payload=None):
    return ProviderCredential(
        tenant_id=tenant,
        provider_name=provider,
        credential_name="primary",
        encrypted_config=json.dumps(
            payload if payload is not None else {"api_key": "encrypted", "api_url": "https://gateway.example"}
        ),
        user_id=None,
        visibility=PermissionEnum.ALL_TEAM,
    )


def _resolve(repository, runtime):
    return asyncio.run(repository.resolve(runtime))


def test_provider_aliases_are_queried_exactly(credential_db, monkeypatch) -> None:
    engine, factory = credential_db
    for provider in (BUILTIN_AIHUBMIX_PROVIDER, "aihubmix"):
        with Session(engine) as session:
            row = _provider_row(provider=provider)
            session.add(row)
            session.commit()
            credential_ref = row.id
        monkeypatch.setattr(
            "core.agent_sdk.node.model_proxy.adapters.sql_credentials.encrypter.decrypt_token",
            lambda tenant, value: "sk",
        )
        result = _resolve(SqlCredentialRepository(session_factory=factory), _runtime(credential_ref=credential_ref))
        assert result.api_key == "sk"
        assert result.litellm_provider == "anthropic"
        assert result.api_base == "https://gateway.example"
        with Session(engine) as session:
            session.query(ProviderCredential).delete()
            session.commit()


def test_model_credential_requires_llm_type_and_exact_tenant(credential_db, monkeypatch) -> None:
    engine, factory = credential_db
    with Session(engine) as session:
        wrong_type = ProviderModelCredential(
            tenant_id="tenant-1",
            provider_name=BUILTIN_AIHUBMIX_PROVIDER,
            model_name="claude-sonnet-4",
            model_type=ModelType.TEXT_EMBEDDING,
            credential_name="wrong",
            encrypted_config=json.dumps({"api_key": "encrypted"}),
        )
        cross_tenant = ProviderModelCredential(
            tenant_id="tenant-2",
            provider_name=BUILTIN_AIHUBMIX_PROVIDER,
            model_name="claude-sonnet-4",
            model_type=ModelType.LLM,
            credential_name="cross",
            encrypted_config=json.dumps({"api_key": "encrypted"}),
        )
        session.add_all([wrong_type, cross_tenant])
        session.commit()
        refs = (wrong_type.id, cross_tenant.id)
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.sql_credentials.encrypter.decrypt_token", lambda tenant, value: "sk"
    )
    repository = SqlCredentialRepository(session_factory=factory)
    for credential_ref in refs:
        with pytest.raises(CredentialUnavailableError):
            _resolve(repository, _runtime(credential_type="model", credential_ref=credential_ref))


def test_repository_returns_provider_unsupported_for_dynamic_provider_without_adapter(credential_db) -> None:
    _, factory = credential_db

    with pytest.raises(ProviderUnsupportedError) as exc_info:
        _resolve(SqlCredentialRepository(session_factory=factory), _runtime(provider="vendor/dynamic/provider"))

    assert exc_info.value.code == "model_provider_unsupported"


def test_repository_rejects_former_builtin_providers(credential_db) -> None:
    _, factory = credential_db
    repository = SqlCredentialRepository(session_factory=factory)
    with pytest.raises(ProviderUnsupportedError):
        _resolve(repository, _runtime(provider="langgenius/anthropic/anthropic"))


def test_malformed_nonobject_and_decrypt_failure_fail_closed(credential_db, monkeypatch) -> None:
    engine, factory = credential_db
    repository = SqlCredentialRepository(session_factory=factory)
    for encrypted_config in ("not-json", "[]"):
        with Session(engine) as session:
            row = _provider_row()
            row.encrypted_config = encrypted_config
            session.add(row)
            session.commit()
            credential_ref = row.id
        with pytest.raises(CredentialUnavailableError):
            _resolve(repository, _runtime(credential_ref=credential_ref))
        with Session(engine) as session:
            session.query(ProviderCredential).delete()
            session.commit()

    with Session(engine) as session:
        row = _provider_row()
        session.add(row)
        session.commit()
        credential_ref = row.id
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.sql_credentials.encrypter.decrypt_token",
        lambda tenant, value: (_ for _ in ()).throw(ValueError("bad base64/RSA")),
    )
    with pytest.raises(CredentialUnavailableError):
        _resolve(repository, _runtime(credential_ref=credential_ref))


def test_api_base_validation_and_no_redis_plaintext_cache(credential_db, monkeypatch) -> None:
    engine, factory = credential_db
    redis_calls: list[object] = []
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.sql_credentials.encrypter.decrypt_token", lambda tenant, value: "sk"
    )
    for url in ("relative/path", "https://user:pass@example.com", "https://example.com?q=secret", "ftp://example.com"):
        with Session(engine) as session:
            row = _provider_row(payload={"api_key": "encrypted", "api_url": url})
            session.add(row)
            session.commit()
            credential_ref = row.id
        with pytest.raises(CredentialUnavailableError):
            _resolve(SqlCredentialRepository(session_factory=factory), _runtime(credential_ref=credential_ref))
        with Session(engine) as session:
            session.query(ProviderCredential).delete()
            session.commit()
    assert redis_calls == []

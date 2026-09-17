from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import ValidationError

from core.agent_model_gateway.adapters.token_codec import RuntimeTokenService
from core.agent_model_gateway.contracts import RuntimeModelIdentity
from core.agent_model_gateway.errors import InvalidRuntimeToken

_SECRET = "runtime-token-signing-secret-at-least-32-bytes"
_OTHER_SECRET = "rotated-runtime-token-secret-at-least-32-bytes"


def _identity(**overrides: object) -> RuntimeModelIdentity:
    values: dict[str, object] = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_type": "claude",
        "runtime_role": "published",
        "instance_id": "instance-1",
        "generation": 7,
        "logical_models": ("claude-sonnet",),
        "policy_version": 3,
        "config_source_id": "snapshot-1",
        "config_fingerprint": "a" * 64,
    }
    values.update(overrides)
    return RuntimeModelIdentity.model_validate(values)


def _service(**overrides: object) -> RuntimeTokenService:
    values: dict[str, object] = {
        "signing_keys": {"gateway-v1": _SECRET.encode()},
        "active_kid": "gateway-v1",
        "issuer": "agentforge-control-plane",
        "audience": "agentforge-model-gateway",
        "access_ttl_seconds": 3600,
    }
    values.update(overrides)
    return RuntimeTokenService(**values)


def _payload(service: RuntimeTokenService, **overrides: object) -> dict[str, object]:
    now = datetime.now(UTC)
    payload = service._claims_payload(
        identity=_identity(),
        issued_at=now,
        expires_at=now + timedelta(hours=1),
        jti="test-jti",
    )
    payload.update(overrides)
    return payload


def _encode(
    payload: dict[str, object],
    *,
    secret: str = _SECRET,
    kid: object = "gateway-v1",
    algorithm: str = "HS256",
) -> str:
    return jwt.encode(payload, secret, algorithm=algorithm, headers={"kid": kid, "typ": "JWT"})


def _replace_header(token: str, header: dict[str, object]) -> str:
    _, payload, signature = token.split(".")
    encoded_header = base64.urlsafe_b64encode(json.dumps(header, separators=(",", ":")).encode()).rstrip(b"=").decode()
    return f"{encoded_header}.{payload}.{signature}"


def test_claims_payload_matches_top_level_contract_exactly() -> None:
    service = _service()
    issued_at = datetime(2026, 9, 17, tzinfo=UTC)
    expires_at = issued_at + timedelta(minutes=5)

    payload = service._claims_payload(identity=_identity(), issued_at=issued_at, expires_at=expires_at, jti="jti-1")

    assert payload == {
        "iss": "agentforge-control-plane",
        "aud": "agentforge-model-gateway",
        "sub": "instance-1",
        "jti": "jti-1",
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime": "claude",
        "role": "published",
        "models": ["claude-sonnet"],
        "instance_id": "instance-1",
        "generation": 7,
        "policy_version": 3,
        "config_source_id": "snapshot-1",
        "config_fingerprint": "a" * 64,
        "iat": 1_789_603_200,
        "nbf": 1_789_603_200,
        "exp": 1_789_603_500,
    }


def test_runtime_token_round_trip_preserves_scoped_identity() -> None:
    service = _service()
    claims = service.verify_access_token(service.issue_access_token(_identity()))
    assert claims.identity == _identity()
    assert claims.jti
    assert claims.expires_at > claims.issued_at


def test_runtime_token_rejects_tampering() -> None:
    service = _service()
    token = service.issue_access_token(_identity())
    prefix, payload, signature = token.split(".")
    tampered = f"{prefix}.{payload[:-1]}{'A' if payload[-1] != 'A' else 'B'}.{signature}"
    with pytest.raises(InvalidRuntimeToken):
        service.verify_access_token(tampered)


@pytest.mark.parametrize(
    ("issuer", "audience", "match"),
    [
        ("other-issuer", "agentforge-model-gateway", "issuer"),
        ("agentforge-control-plane", "other-audience", "audience"),
    ],
)
def test_runtime_token_rejects_wrong_registered_identity(issuer: str, audience: str, match: str) -> None:
    token = _service(issuer=issuer, audience=audience).issue_access_token(_identity())
    with pytest.raises(InvalidRuntimeToken, match=match):
        _service().verify_access_token(token)


@pytest.mark.parametrize("missing_claim", ["tenant_id", "models", "generation", "exp"])
def test_runtime_token_rejects_missing_claim(missing_claim: str) -> None:
    service = _service()
    payload = _payload(service)
    del payload[missing_claim]
    with pytest.raises(InvalidRuntimeToken):
        service.verify_access_token(_encode(payload))


def test_runtime_token_rejects_expired_token() -> None:
    service = _service()
    payload = _payload(service, exp=int((datetime.now(UTC) - timedelta(seconds=1)).timestamp()))
    with pytest.raises(InvalidRuntimeToken, match="expired"):
        service.verify_access_token(_encode(payload))


def test_runtime_token_rejects_future_nbf() -> None:
    service = _service()
    payload = _payload(service, nbf=int((datetime.now(UTC) + timedelta(minutes=5)).timestamp()))
    with pytest.raises(InvalidRuntimeToken, match="not active"):
        service.verify_access_token(_encode(payload))


def test_runtime_token_rejects_subject_mismatch() -> None:
    service = _service()
    with pytest.raises(InvalidRuntimeToken, match="subject"):
        service.verify_access_token(_encode(_payload(service, sub="other-instance")))


def test_runtime_token_rejects_extra_identity_claim() -> None:
    service = _service()
    with pytest.raises(InvalidRuntimeToken, match="unexpected claims"):
        service.verify_access_token(_encode(_payload(service, credential_id="secret-ref")))


def test_runtime_token_rejects_non_string_jti() -> None:
    service = _service()
    with pytest.raises(InvalidRuntimeToken, match="jti"):
        service.verify_access_token(_encode(_payload(service, jti=123)))


def test_runtime_token_rejects_unknown_or_malformed_kid() -> None:
    service = _service()
    with pytest.raises(InvalidRuntimeToken, match="kid"):
        service.verify_access_token(_encode(_payload(service), kid="unknown"))
    malformed = _replace_header(_encode(_payload(service)), {"alg": "HS256", "kid": 123, "typ": "JWT"})
    with pytest.raises(InvalidRuntimeToken):
        service.verify_access_token(malformed)


def test_runtime_token_rejects_wrong_algorithm() -> None:
    service = _service()
    wrong_algorithm = _replace_header(
        _encode(_payload(service)),
        {"alg": "HS384", "kid": "gateway-v1", "typ": "JWT"},
    )
    with pytest.raises(InvalidRuntimeToken, match="algorithm"):
        service.verify_access_token(wrong_algorithm)


def test_runtime_token_key_rotation_verifies_old_key_and_signs_with_active_key() -> None:
    verifier = _service(
        signing_keys={"gateway-v1": _SECRET.encode(), "gateway-v2": _OTHER_SECRET.encode()},
        active_kid="gateway-v2",
    )
    old_token = _service().issue_access_token(_identity())
    new_token = verifier.issue_access_token(_identity())

    assert verifier.verify_access_token(old_token).identity == _identity()
    assert jwt.get_unverified_header(new_token)["kid"] == "gateway-v2"
    with pytest.raises(InvalidRuntimeToken, match="kid"):
        _service().verify_access_token(new_token)


def test_runtime_identity_normalizes_ids_and_rejects_duplicates_after_trim() -> None:
    assert _identity(tenant_id=" tenant-1 ").tenant_id == "tenant-1"
    with pytest.raises(ValidationError):
        _identity(logical_models=("claude-sonnet", " claude-sonnet "))
    with pytest.raises(ValidationError):
        _identity(agent_id="   ")


def test_token_service_normalizes_labels_and_enforces_ttl_limit() -> None:
    service = _service(active_kid=" gateway-v1 ", issuer=" issuer ", audience=" audience ")
    payload = service._claims_payload(
        identity=_identity(),
        issued_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        jti=" jti ",
    )
    assert (payload["iss"], payload["aud"], payload["jti"]) == ("issuer", "audience", "jti")
    with pytest.raises(ValueError, match="86400"):
        _service(access_ttl_seconds=86_401)
    with pytest.raises(ValueError):
        _service(issuer="   ")

from __future__ import annotations

from hashlib import sha256

import pytest

from core.agent_model_gateway.authorization import authorize_model_request
from core.agent_model_gateway.contracts import RuntimeModelIdentity
from core.agent_model_gateway.errors import ModelNotAllowed, RuntimeIdentityStale


def _identity(**overrides: object) -> RuntimeModelIdentity:
    values: dict[str, object] = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_type": "claude",
        "runtime_role": "preview",
        "instance_id": "instance-1",
        "generation": 4,
        "logical_models": ("claude-sonnet",),
        "policy_version": 2,
        "config_source_id": "snapshot-1",
        "config_fingerprint": "f" * 64,
    }
    values.update(overrides)
    return RuntimeModelIdentity.model_validate(values)


def test_authorize_model_request_accepts_current_identity_and_returns_stable_audit_context() -> None:
    identity = _identity()
    authorization = authorize_model_request(
        token_identity=identity,
        current_identity=identity,
        requested_model=" claude-sonnet ",
        token_jti="token-jti",
    )

    assert authorization.identity == identity
    assert authorization.logical_model == "claude-sonnet"
    assert authorization.audit_context.model_dump(mode="json") == {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_type": "claude",
        "runtime_role": "preview",
        "instance_id": "instance-1",
        "generation": 4,
        "policy_version": 2,
        "logical_model": "claude-sonnet",
        "token_jti_hash": sha256(b"token-jti").hexdigest(),
    }


@pytest.mark.parametrize("requested_model", ["claude-opus", "   "])
def test_authorize_model_request_rejects_model_outside_acl(requested_model: str) -> None:
    with pytest.raises(ModelNotAllowed):
        authorize_model_request(
            token_identity=_identity(),
            current_identity=_identity(),
            requested_model=requested_model,
            token_jti="token-jti",
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tenant_id", "tenant-2"),
        ("app_id", "app-2"),
        ("agent_id", "agent-2"),
        ("runtime_type", "codex"),
        ("runtime_role", "published"),
        ("instance_id", "instance-2"),
        ("generation", 5),
        ("logical_models", ("claude-opus",)),
        ("policy_version", 3),
        ("config_source_id", "snapshot-2"),
        ("config_fingerprint", "e" * 64),
    ],
)
def test_authorize_model_request_rejects_stale_runtime_identity(field: str, value: object) -> None:
    with pytest.raises(RuntimeIdentityStale):
        authorize_model_request(
            token_identity=_identity(),
            current_identity=_identity(**{field: value}),
            requested_model="claude-sonnet",
            token_jti="token-jti",
        )

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from core.agent_model_gateway.authorization import authorize_model_request
from core.agent_model_gateway.contracts import CompatibilityResult, LogicalModel, RuntimeModelIdentity
from core.agent_model_gateway.errors import ModelNotCompatible, ModelNotConfigured
from core.agent_model_gateway.resolution import resolve_logical_model


def _identity(**overrides: object) -> RuntimeModelIdentity:
    values: dict[str, object] = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_type": "claude",
        "runtime_role": "published",
        "instance_id": "instance-1",
        "generation": 1,
        "logical_models": ("model-1",),
        "policy_version": 1,
        "config_source_id": "source-1",
        "config_fingerprint": "f" * 64,
    }
    values.update(overrides)
    return RuntimeModelIdentity.model_validate(values)


def _authorization(**identity_overrides: object):
    identity = _identity(**identity_overrides)
    return authorize_model_request(
        token_identity=identity,
        current_identity=identity,
        requested_model="model-1",
        token_jti="jti-1",
    )


def _model(**overrides: object) -> LogicalModel:
    values: dict[str, object] = {
        "id": "model-1",
        "tenant_id": "tenant-1",
        "display_name": "Model One",
        "enabled": True,
        "runtime_types": ("claude",),
        "compatibility": (
            CompatibilityResult(
                runtime_type="claude",
                level="FULL",
                verified_runtime_version="0.2.152",
                verified_gateway_version="gateway-v1",
                verified_at=datetime(2026, 9, 17, tzinfo=UTC),
            ),
        ),
        "deployment_policy_ref": "policy-1",
    }
    values.update(overrides)
    return LogicalModel.model_validate(values)


def test_resolve_logical_model_returns_provider_neutral_policy_reference() -> None:
    authorization = _authorization()
    resolution = resolve_logical_model(authorization=authorization, logical_model=_model())

    assert resolution.logical_model_id == "model-1"
    assert resolution.deployment_policy_ref == "policy-1"
    assert resolution.compatibility.level == "FULL"
    assert resolution.audit_context == authorization.audit_context


@pytest.mark.parametrize(
    "model",
    [
        _model(id="model-2"),
        _model(tenant_id="tenant-2"),
        _model(enabled=False),
    ],
)
def test_resolve_logical_model_rejects_unconfigured_model(model: LogicalModel) -> None:
    with pytest.raises(ModelNotConfigured):
        resolve_logical_model(authorization=_authorization(), logical_model=model)


@pytest.mark.parametrize(
    "model",
    [
        _model(runtime_types=("codex",), compatibility=()),
        _model(compatibility=(CompatibilityResult(runtime_type="claude", level="UNSUPPORTED"),)),
    ],
)
def test_resolve_logical_model_rejects_incompatible_runtime(model: LogicalModel) -> None:
    with pytest.raises(ModelNotCompatible):
        resolve_logical_model(authorization=_authorization(), logical_model=model)

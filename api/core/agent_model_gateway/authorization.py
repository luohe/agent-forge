"""Inference authorization policy independent of transport and persistence."""

from hashlib import sha256

from core.agent_model_gateway.contracts import AuditContext, ModelAuthorization, RuntimeModelIdentity
from core.agent_model_gateway.errors import ModelNotAllowed, RuntimeIdentityStale

_IDENTITY_BINDING_FIELDS = (
    "tenant_id",
    "app_id",
    "agent_id",
    "runtime_type",
    "runtime_role",
    "instance_id",
    "generation",
    "policy_version",
    "config_source_id",
    "config_fingerprint",
    "logical_models",
)


def authorize_model_request(
    *,
    token_identity: RuntimeModelIdentity,
    current_identity: RuntimeModelIdentity,
    requested_model: str,
    token_jti: str,
) -> ModelAuthorization:
    """Fail closed unless the token is current and grants the normalized logical model."""
    if any(getattr(token_identity, field) != getattr(current_identity, field) for field in _IDENTITY_BINDING_FIELDS):
        raise RuntimeIdentityStale("runtime identity is stale")
    normalized_model = requested_model.strip()
    if not normalized_model or normalized_model not in token_identity.logical_models:
        raise ModelNotAllowed("logical model is not allowed")
    normalized_jti = token_jti.strip()
    if not normalized_jti:
        raise ValueError("token_jti must not be blank")
    audit_context = AuditContext(
        tenant_id=token_identity.tenant_id,
        app_id=token_identity.app_id,
        agent_id=token_identity.agent_id,
        runtime_type=token_identity.runtime_type,
        runtime_role=token_identity.runtime_role,
        instance_id=token_identity.instance_id,
        generation=token_identity.generation,
        policy_version=token_identity.policy_version,
        logical_model=normalized_model,
        token_jti_hash=sha256(normalized_jti.encode()).hexdigest(),
    )
    return ModelAuthorization(identity=token_identity, logical_model=normalized_model, audit_context=audit_context)

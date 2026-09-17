"""Pure logical-model resolution policy."""

from core.agent_model_gateway.contracts import (
    CompatibilityLevel,
    LogicalModel,
    LogicalModelResolution,
    ModelAuthorization,
)
from core.agent_model_gateway.errors import ModelNotCompatible, ModelNotConfigured

_ALLOWED_LEVELS = frozenset(
    {
        CompatibilityLevel.FULL,
        CompatibilityLevel.STANDARD,
        CompatibilityLevel.BASIC,
    }
)


def resolve_logical_model(
    *,
    authorization: ModelAuthorization,
    logical_model: LogicalModel,
) -> LogicalModelResolution:
    """Resolve an authorized logical model without persistence or vendor details."""
    if logical_model.id != authorization.logical_model:
        raise ModelNotConfigured("logical model does not match authorization")
    if logical_model.tenant_id is not None and logical_model.tenant_id != authorization.identity.tenant_id:
        raise ModelNotConfigured("logical model is not configured for tenant")
    if not logical_model.enabled:
        raise ModelNotConfigured("logical model is disabled")
    runtime_type = authorization.identity.runtime_type
    if runtime_type not in logical_model.runtime_types:
        raise ModelNotCompatible("logical model does not support runtime")
    compatibility = next(
        (result for result in logical_model.compatibility if result.runtime_type == runtime_type),
        None,
    )
    if compatibility is None or compatibility.level not in _ALLOWED_LEVELS:
        raise ModelNotCompatible("logical model is not compatible with runtime")
    return LogicalModelResolution(
        logical_model_id=logical_model.id,
        deployment_policy_ref=logical_model.deployment_policy_ref,
        compatibility=compatibility,
        audit_context=authorization.audit_context,
    )

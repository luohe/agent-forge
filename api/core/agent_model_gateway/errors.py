"""Stable policy errors raised by the Agent Model Gateway core."""


class AgentModelGatewayError(Exception):
    """Base error for gateway policy failures."""


class InvalidRuntimeToken(AgentModelGatewayError):  # noqa: N818
    """The runtime credential failed cryptographic or claims validation."""


class RuntimeIdentityStale(AgentModelGatewayError):  # noqa: N818
    """The token identity no longer matches the authoritative runtime identity."""


class ModelNotAllowed(AgentModelGatewayError):  # noqa: N818
    """The requested logical model is outside the token ACL."""


class ModelNotCompatible(AgentModelGatewayError):  # noqa: N818
    """The logical model does not satisfy the runtime compatibility gate."""


class ModelNotConfigured(AgentModelGatewayError):  # noqa: N818
    """The logical model is unavailable in the authorized tenant scope."""

"""Stable model_* errors translated by the model-proxy HTTP boundary."""


class ModelProxyError(Exception):
    code = "model_proxy_error"
    status = 500

    def __init__(self, message: str = "", *, detail: str | None = None):
        # `message` stays the internal, potentially sensitive text (Exception.args);
        # `detail` is an explicitly sanitized, safe-to-expose upstream reason the
        # HTTP boundary may echo to the SDK. Internal errors leave it unset so the
        # boundary falls back to the stable `code` and never leaks secrets.
        super().__init__(message)
        self.detail = detail


class InvalidModelRequestError(ModelProxyError, ValueError):
    code = "model_invalid_request"
    status = 400


class ModelRequestTooLargeError(ModelProxyError):
    code = "model_request_too_large"
    status = 413


class IdentityResolutionError(ModelProxyError, LookupError):
    code = "model_runtime_identity_unavailable"
    status = 401


class RuntimeModelUnavailableError(ModelProxyError, LookupError):
    code = "model_runtime_unavailable"
    status = 409


class CredentialUnavailableError(ModelProxyError, LookupError):
    code = "model_credential_unavailable"
    status = 503


class ProviderUnsupportedError(ModelProxyError):
    code = "model_provider_unsupported"
    status = 422


class ModelCapabilityError(ProviderUnsupportedError):
    code = "model_capability_unsupported"


class UnsafeEndpointError(CredentialUnavailableError):
    code = "model_endpoint_unsafe"
    status = 422


class ProviderRequestError(ModelProxyError):
    code = "model_provider_invalid_request"
    status = 400


class ProviderAuthenticationError(ModelProxyError):
    code = "model_provider_authentication_failed"
    status = 401


class ProviderPermissionError(ModelProxyError):
    code = "model_provider_permission_denied"
    status = 403


class ProviderRateLimitError(ModelProxyError):
    code = "model_provider_rate_limited"
    status = 429


class ProviderTimeoutError(ModelProxyError):
    code = "model_provider_timeout"
    status = 504


class ProviderOverloadedError(ModelProxyError):
    code = "model_provider_overloaded"
    status = 529


class ProviderFailureError(ModelProxyError):
    code = "model_provider_failure"
    status = 502

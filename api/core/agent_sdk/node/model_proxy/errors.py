"""Fail-closed errors translated by the Node model-proxy HTTP boundary."""


class ModelProxyError(Exception):
    code = "model_proxy_error"
    status = 500


class IdentityResolutionError(ModelProxyError, LookupError):
    code = "runtime_identity_unavailable"
    status = 401


class RuntimeModelUnavailableError(ModelProxyError, LookupError):
    code = "runtime_model_unavailable"
    status = 409


class CredentialUnavailableError(ModelProxyError, LookupError):
    code = "model_credential_unavailable"
    status = 503


class ProviderUnsupportedError(ModelProxyError):
    code = "model_provider_unsupported"
    status = 422


class ProviderTimeoutError(ModelProxyError):
    code = "model_provider_timeout"
    status = 504


class ProviderFailureError(ModelProxyError):
    code = "model_provider_failure"
    status = 502

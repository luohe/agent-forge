from libs.exception import BaseHTTPException


class AgentConfigNotReadyHTTPError(BaseHTTPException):
    error_code = "agent_config_not_ready"
    description = "The agent configuration cannot produce a runnable agent yet."
    code = 422


class UnsupportedRuntimeConfigHTTPError(BaseHTTPException):
    error_code = "unsupported_runtime_config"
    description = "The submitted agent soul carries fields outside the supported set."
    code = 422

from libs.exception import BaseHTTPException


class AgentConfigNotReadyHTTPError(BaseHTTPException):
    error_code = "agent_config_not_ready"
    description = "The agent configuration cannot produce a runnable agent yet."
    code = 422


class UnsupportedRuntimeConfigHTTPError(BaseHTTPException):
    error_code = "unsupported_runtime_config"
    description = "The submitted agent soul carries fields outside the supported set."
    code = 422


class AppInstanceUnavailableHTTPError(BaseHTTPException):
    error_code = "app_instance_unavailable"
    description = "The bound App node/container is unavailable; retry later."
    code = 409


class AppInstanceMaintenanceHTTPError(BaseHTTPException):
    error_code = "app_instance_maintenance"
    description = "The App is in over-quota maintenance mode; only file deletion is allowed."
    code = 409


class AppInstanceInitializingHTTPError(BaseHTTPException):
    error_code = "app_instance_initializing"
    description = "The App instance is being provisioned; wait and retry."
    code = 409


class MessageTooLargeHTTPError(BaseHTTPException):
    error_code = "message_too_large"
    description = "The message text exceeds the 65536-byte limit."
    code = 413


class EmptyMessageHTTPError(BaseHTTPException):
    error_code = "empty_message"
    description = "The message must carry text or at least one file."
    code = 422


class UnsupportedAttachmentHTTPError(BaseHTTPException):
    error_code = "unsupported_attachment"
    description = "Message attachments are not supported by the runtime yet."
    code = 422


class InteractionNotFoundHTTPError(BaseHTTPException):
    error_code = "interaction_not_found"
    description = "No pending interaction for this request id."
    code = 404


class InteractionAlreadyResolvedHTTPError(BaseHTTPException):
    error_code = "interaction_already_resolved"
    description = "This interaction has already been answered."
    code = 409


class ApprovalAuthorityTransferredHTTPError(BaseHTTPException):
    error_code = "approval_authority_transferred"
    description = "Approval authority has moved to another session participant."
    code = 409


class RuntimeControlRejectedHTTPError(BaseHTTPException):
    error_code = "runtime_control_rejected"
    description = "The requested runtime control change was rejected."
    code = 409

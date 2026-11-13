from libs.exception import BaseHTTPException


class AppUnavailableError(BaseHTTPException):
    error_code = "app_unavailable"
    description = "App unavailable, please check your app configurations."
    code = 400


class AgentNotPublishedError(BaseHTTPException):
    error_code = "agent_not_published"
    description = "Agent has not been published. Please publish the Agent before using the API."
    code = 400


class AgentNotFoundError(BaseHTTPException):
    error_code = "agent_not_found"
    description = "Agent not found."
    code = 404


class AppInstanceInitializingError(BaseHTTPException):
    error_code = "app_instance_initializing"
    description = "The App instance is being provisioned; wait and retry."
    code = 409


class AppInstanceMaintenanceError(BaseHTTPException):
    error_code = "app_instance_maintenance"
    description = "The App instance is in maintenance mode."
    code = 409


class AppInstanceUnavailableError(BaseHTTPException):
    error_code = "app_instance_unavailable"
    description = "The App runtime is unavailable; retry later."
    code = 409


class AppInstanceConfigFaultError(BaseHTTPException):
    error_code = "app_instance_config_fault"
    description = "The bound node permanently rejected the lifecycle request; the instance cannot start until the deployment is fixed."
    code = 409


class SessionBusyError(BaseHTTPException):
    error_code = "session_busy"
    description = "The session already has an active run."
    code = 409


class RunNotActiveError(BaseHTTPException):
    error_code = "run_not_active"
    description = "The targeted run is not active."
    code = 409


class RunTimeoutError(BaseHTTPException):
    error_code = "run_timeout"
    description = "Agent run exceeded its execution deadline."
    code = 504


class PermissionDeniedError(BaseHTTPException):
    error_code = "permission_denied"
    description = "The Agent run was denied permission."
    code = 403


class InteractionNotFoundError(BaseHTTPException):
    error_code = "interaction_not_found"
    description = "The interaction does not exist or has expired."
    code = 404


class InteractionAlreadyResolvedError(BaseHTTPException):
    error_code = "interaction_already_resolved"
    description = "The interaction has already been resolved."
    code = 409


class ApprovalAuthorityTransferredError(BaseHTTPException):
    error_code = "approval_authority_transferred"
    description = "Approval authority has transferred to another caller."
    code = 409


class AgentRunError(BaseHTTPException):
    error_code = "agent_run_error"
    description = "Agent run failed."
    code = 500


class NotCompletionAppError(BaseHTTPException):
    error_code = "not_completion_app"
    description = "Please check if your Completion app mode matches the right API route."
    code = 400


class NotChatAppError(BaseHTTPException):
    error_code = "not_chat_app"
    description = "Please check if your app mode matches the right API route."
    code = 400


class NotWorkflowAppError(BaseHTTPException):
    error_code = "not_workflow_app"
    description = "Please check if your app mode matches the right API route."
    code = 400


class WorkflowVersionExecutionNotAllowedError(BaseHTTPException):
    error_code = "workflow_version_execution_not_allowed"
    description = "Workflow version execution is not available on your current plan. Please upgrade to a paid plan."
    code = 403


class ConversationCompletedError(BaseHTTPException):
    error_code = "conversation_completed"
    description = "The conversation has ended. Please start a new conversation."
    code = 400


class ProviderNotInitializeError(BaseHTTPException):
    error_code = "provider_not_initialize"
    description = (
        "No valid model provider credentials found. "
        "Please go to Settings -> Model Provider to complete your provider credentials."
    )
    code = 400


class ProviderQuotaExceededError(BaseHTTPException):
    error_code = "provider_quota_exceeded"
    description = (
        "Your quota for Dify Hosted OpenAI has been exhausted. "
        "Please go to Settings -> Model Provider to complete your own provider credentials."
    )
    code = 400


class ProviderModelCurrentlyNotSupportError(BaseHTTPException):
    error_code = "model_currently_not_support"
    description = "Dify Hosted OpenAI trial currently not support the GPT-4 model."
    code = 400


class CompletionRequestError(BaseHTTPException):
    error_code = "completion_request_error"
    description = "Completion request failed."
    code = 400


class NoAudioUploadedError(BaseHTTPException):
    error_code = "no_audio_uploaded"
    description = "Please upload your audio."
    code = 400


class AudioTooLargeError(BaseHTTPException):
    error_code = "audio_too_large"
    description = "Audio size exceeded. {message}"
    code = 413


class UnsupportedAudioTypeError(BaseHTTPException):
    error_code = "unsupported_audio_type"
    description = "Audio type not allowed."
    code = 415


class ProviderNotSupportSpeechToTextError(BaseHTTPException):
    error_code = "provider_not_support_speech_to_text"
    description = "Provider not support speech to text."
    code = 400


class SpeechToTextDisabledError(BaseHTTPException):
    error_code = "speech_to_text_disabled"
    description = "Speech to text is disabled."
    code = 400


class FileNotFoundError(BaseHTTPException):
    error_code = "file_not_found"
    description = "The requested file was not found."
    code = 404


class FileAccessDeniedError(BaseHTTPException):
    error_code = "file_access_denied"
    description = "Access to the requested file is denied."
    code = 403


# ─────── offline login binding remote endpoints (app-remote-login-binding v3.5) ───────
#
# 类命名约定: ``ExternalApi.handle_http_exception`` 的 wire ``code`` 由**类名
# snake_case 推导**(不读 ``error_code`` 字段)。下列类刻意不带 ``Error`` 后缀,
# 类名 snake_case 即契约 code (TRD §3.7 的 ``*Error`` 名字只作描述)。
# 重命名类即破坏前端/调用方按字面量判别的契约。
#
# v3.5: selections 链路下线,``BulkSelectionNotFound`` (``bulk_selection_not_found``)
# 随之删除,不入契约;凭证改为 path 内 ``api_token.id`` 直查后,``ForbiddenTokenType``
# (``forbidden_token_type``) 亦不区分 — id 不存在或类型不符统一 ``Unauthorized`` (401)。


class InvalidParam(BaseHTTPException):
    """请求参数不合法(Cookie 头缺失 / scope 下无可授权行)— 400 ``invalid_param``。"""

    error_code = "invalid_param"
    description = "Cookie header must be provided"
    code = 400


class ForbiddenOperator(BaseHTTPException):
    """token owner 不存在或无权限操作 — 403 ``forbidden_operator``。"""

    error_code = "forbidden_operator"
    description = "The olb- key owner account no longer exists"
    code = 403


class RateLimitExceeded(BaseHTTPException):
    """超出 App 级远程调用配额 (60 次/分)— 429 ``rate_limit_exceeded``,带 ``Retry-After``。"""

    error_code = "rate_limit_exceeded"
    description = "Too many requests for this app. Try again later."
    code = 429

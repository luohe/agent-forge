from libs.exception import BaseHTTPException


class AppUnavailableError(BaseHTTPException):
    error_code = "app_unavailable"
    description = "App unavailable, please check your app configurations."
    code = 400


class AgentNotPublishedError(BaseHTTPException):
    error_code = "agent_not_published"
    description = "Agent has not been published. Please publish the Agent before using the web app."
    code = 400


class SiteUnavailableError(BaseHTTPException):
    error_code = "site_unavailable"
    description = "The app has been taken offline."
    code = 404


class WebAppAuthRequiredError(BaseHTTPException):
    error_code = "web_sso_auth_required"
    description = "Web app authentication required."
    code = 401


class WebAppAuthAccessDeniedError(BaseHTTPException):
    error_code = "web_app_access_denied"
    description = "You do not have permission to access this web app."
    # 403: 身份有效但不在白名单。若保持 401,web 端 token 刷新链路会把它当
    # 「会话过期」处理,清掉登录态重登,而重登后必然再次拒绝 → 无限循环。
    code = 403


class AppInstanceUnavailableHTTPError(BaseHTTPException):
    error_code = "app_instance_unavailable"
    description = "The bound App node/container is unavailable; retry later."
    code = 409


class AppInstanceConfigFaultHTTPError(BaseHTTPException):
    error_code = "app_instance_config_fault"
    description = "The bound node permanently rejected the lifecycle request; the instance cannot start until the deployment is fixed."
    code = 409


class AppInstanceMaintenanceHTTPError(BaseHTTPException):
    error_code = "app_instance_maintenance"
    description = "The App is in over-quota maintenance mode; only file deletion is allowed."
    code = 409


class AppInstanceInitializingHTTPError(BaseHTTPException):
    error_code = "app_instance_initializing"
    description = "The App instance is being provisioned; wait and retry."
    code = 409


class WorkspaceInvalidPathHTTPError(BaseHTTPException):
    error_code = "workspace_invalid_path"
    description = "The workspace path is invalid."
    code = 400


class WorkspaceEntryNotFoundHTTPError(BaseHTTPException):
    error_code = "workspace_entry_not_found"
    description = "The workspace entry does not exist."
    code = 404


class WorkspaceEntryExistsHTTPError(BaseHTTPException):
    error_code = "workspace_entry_exists"
    description = "The workspace destination already exists."
    code = 409


class WorkspaceDirectoryNotEmptyHTTPError(BaseHTTPException):
    error_code = "workspace_directory_not_empty"
    description = "The workspace directory is not empty."
    code = 409


class WorkspaceEntryTypeConflictHTTPError(BaseHTTPException):
    error_code = "workspace_entry_type_conflict"
    description = "The workspace entry type is incompatible with the operation."
    code = 409


class WorkspaceIOConflictHTTPError(BaseHTTPException):
    error_code = "workspace_io_conflict"
    description = "The workspace entry changed during the operation."
    code = 409


class WorkspaceOperationTooLargeHTTPError(BaseHTTPException):
    error_code = "workspace_operation_too_large"
    description = "The workspace operation exceeds its configured limit."
    code = 413


class WorkspaceFileTooLargeHTTPError(BaseHTTPException):
    error_code = "workspace_file_too_large"
    description = "The workspace file exceeds the configured content-size limit."
    code = 413


class WorkspaceOperationUnsupportedHTTPError(BaseHTTPException):
    error_code = "workspace_operation_unsupported"
    description = "The workspace backend cannot provide the requested operation."
    code = 422


class WorkspaceRevisionConflictHTTPError(BaseHTTPException):
    error_code = "workspace_revision_conflict"
    description = "The workspace file changed after it was read."
    code = 409


class MessageTooLargeHTTPError(BaseHTTPException):
    error_code = "message_too_large"
    description = "The message text exceeds the 65536-byte limit."
    code = 413


class EmptyMessageHTTPError(BaseHTTPException):
    error_code = "empty_message"
    description = "The message must carry text or at least one attachment."
    code = 422


class UnsupportedAttachmentHTTPError(BaseHTTPException):
    error_code = "unsupported_attachment"
    description = "Message attachments are not supported by the runtime yet."
    code = 422


class AttachmentInvalidHTTPError(BaseHTTPException):
    error_code = "attachment_invalid"
    description = "The attachment type, encoding, or content is invalid."
    code = 422


class AttachmentTooLargeHTTPError(BaseHTTPException):
    error_code = "attachment_too_large"
    description = "The attachment exceeds its configured limit."
    code = 413


class AttachmentNotFoundHTTPError(BaseHTTPException):
    error_code = "attachment_not_found"
    description = "The attachment is not available."
    code = 404


class AttachmentUnsupportedHTTPError(BaseHTTPException):
    error_code = "attachment_unsupported"
    description = "The attachment content type is not supported."
    code = 415


class AttachmentLimitExceededHTTPError(BaseHTTPException):
    error_code = "attachment_limit_exceeded"
    description = "The message exceeds the attachment limit."
    code = 422


class UploadNotFoundHTTPError(BaseHTTPException):
    error_code = "upload_not_found"
    description = "The attachment upload is unavailable."
    code = 404


class UploadNotReadyHTTPError(BaseHTTPException):
    error_code = "upload_not_ready"
    description = "The attachment upload is not ready."
    code = 409


class AttachmentConflictHTTPError(BaseHTTPException):
    error_code = "attachment_conflict"
    description = "The attachment upload conflicts with an existing upload."
    code = 409


class AttachmentUploadUnavailableHTTPError(BaseHTTPException):
    error_code = "attachment_upload_unavailable"
    description = "The attachment upload service is unavailable; retry later."
    code = 503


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
    description = "Please check if your Workflow app mode matches the right API route."
    code = 400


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


class AppMoreLikeThisDisabledError(BaseHTTPException):
    error_code = "app_more_like_this_disabled"
    description = "The 'More like this' feature is disabled. Please refresh your page."
    code = 403


class AppSuggestedQuestionsAfterAnswerDisabledError(BaseHTTPException):
    error_code = "app_suggested_questions_after_answer_disabled"
    description = "The 'Suggested Questions After Answer' feature is disabled. Please refresh your page."
    code = 403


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


class InvokeRateLimitError(BaseHTTPException):
    """Raised when the Invoke returns rate limit error."""

    error_code = "rate_limit_error"
    description = "Rate Limit Error"
    code = 429


class WebFormRateLimitExceededError(BaseHTTPException):
    error_code = "web_form_rate_limit_exceeded"
    description = "Too many form requests. Please try again later."
    code = 429

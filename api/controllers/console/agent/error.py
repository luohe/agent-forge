from libs.exception import BaseHTTPException


class AgentNodeRequiredHTTPError(BaseHTTPException):
    error_code = "agent_node_required"
    description = "Creating an Agent app requires selecting a node (node_id)."
    code = 400


class AgentNodeNotFoundHTTPError(BaseHTTPException):
    error_code = "agent_node_not_found"
    description = "The node does not exist or is not visible to this workspace."
    code = 404


class AgentNodeNotAvailableHTTPError(BaseHTTPException):
    error_code = "agent_node_not_available"
    description = "The node is offline, unhealthy, or has no remaining app slots."
    code = 409


class AgentNameConflictHTTPError(BaseHTTPException):
    error_code = "agent_name_conflict"
    description = "An agent with this name already exists in this workspace."
    code = 409


class AgentModeNotSupportedHereHTTPError(BaseHTTPException):
    error_code = "agent_mode_not_supported_here"
    description = "Agent apps must be created via POST /console/api/agent with an explicit node_id."
    code = 422


class AgentConfigNotReadyHTTPError(BaseHTTPException):
    error_code = "agent_config_not_ready"
    description = "The agent configuration cannot produce a runnable agent yet."
    code = 422


class UnsupportedRuntimeConfigHTTPError(BaseHTTPException):
    error_code = "unsupported_runtime_config"
    description = "The submitted agent soul carries fields outside the supported set."
    code = 422


class ModelCredentialUnavailableHTTPError(BaseHTTPException):
    error_code = "model_credential_unavailable"
    description = "The selected model credential is unavailable or invalid."
    code = 422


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
    description = "The App is in maintenance mode; workspace reads and cleanup remain available."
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


# ───── agent-node-logical-binding: management surface errors ─────


class InvalidNodeRequestHTTPError(BaseHTTPException):
    error_code = "invalid_node_request"
    description = "The node management request payload is invalid."
    code = 400


class NodeIdConflictHTTPError(BaseHTTPException):
    error_code = "node_id_conflict"
    description = "A logical node with this node_id already exists."
    code = 409


class NodeMgmtNotFoundHTTPError(BaseHTTPException):
    error_code = "node_not_found"
    description = "The logical node does not exist."
    code = 404


class NodeNotBoundHTTPError(BaseHTTPException):
    error_code = "node_not_bound"
    description = "The logical node is not bound to a physical node."
    code = 400


class NodeStillBoundHTTPError(BaseHTTPException):
    error_code = "node_still_bound"
    description = "The logical node is still bound to a physical node; unbind first."
    code = 409


class NodeOwnsAppBindingsHTTPError(BaseHTTPException):
    error_code = "node_owns_app_bindings"
    description = "The logical node still has apps; delete the apps under this node first."
    code = 409


class BindingConflictHTTPError(BaseHTTPException):
    error_code = "binding_conflict"
    description = "The logical node is already bound, or the physical node is bound elsewhere."
    code = 409


class NodeWipingHTTPError(BaseHTTPException):
    error_code = "node_wiping"
    description = "The physical node is wiping its apps content right now; wait until \"清空应用内容\" finishes before binding."
    code = 409


class PhysicalNodeUnavailableHTTPError(BaseHTTPException):
    error_code = "physical_node_unavailable"
    description = "The target physical node's heartbeat is not alive."
    code = 409


# ───── agent-workspace-backup: Console 备份/恢复错误 ─────


class BackupNotEnabledHTTPError(BaseHTTPException):
    error_code = "backup_not_enabled"
    description = "Workspace backup is disabled or the OSS credentials are missing."
    code = 503


class BackupInProgressHTTPError(BaseHTTPException):
    error_code = "backup_in_progress"
    description = "A snapshot is already in progress for this app and role."
    code = 409

class BackupTooLargeHTTPError(BaseHTTPException):
    error_code = "backup_too_large"
    description = "The workspace exceeds the configured backup size cap."
    code = 409


class RestoreInProgressHTTPError(BaseHTTPException):
    error_code = "restore_in_progress"
    description = "A restore is already in progress for this app and role."
    code = 409


class ContainerRunningHTTPError(BaseHTTPException):
    error_code = "container_running"
    description = "The app container must be stopped before restoring; stop it first."
    code = 409


class InvalidSnapshotKeyHTTPError(BaseHTTPException):
    error_code = "invalid_snapshot_key"
    description = "The snapshot key does not belong to this node, app, and role."
    code = 400


class SnapshotNotFoundHTTPError(BaseHTTPException):
    error_code = "snapshot_not_found"
    description = "The snapshot object does not exist in the backup bucket."
    code = 404


class InvalidAppBindingHTTPError(BaseHTTPException):
    error_code = "invalid_app_binding"
    description = "The app is not bound to this node."
    code = 400


class NodeBackupFailedHTTPError(BaseHTTPException):
    error_code = "node_backup_failed"
    description = "The node failed to complete the backup or restore request."
    code = 502

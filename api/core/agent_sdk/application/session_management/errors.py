"""Domain errors for Agent Session Management.

Each error carries the stable wire ``code`` and its HTTP ``status`` so the
Console/Web controllers can translate to an HTTP response without a separate
lookup (error dictionary in the interface contract §12).
"""

from __future__ import annotations


class SessionManagementError(Exception):
    """Base for session-management domain faults."""

    code: str = "session_management_error"
    status: int = 500

    def __init__(self, message: str = "") -> None:
        super().__init__(message or self.code)


class InvalidSessionCursor(SessionManagementError):  # noqa: N818
    code = "invalid_session_cursor"
    status = 400


class InvalidSessionTitle(SessionManagementError):  # noqa: N818
    code = "invalid_session_title"
    status = 400


class InvalidSessionGroupName(SessionManagementError):  # noqa: N818
    """Group name fails validation (empty / too long / control chars)."""

    code = "invalid_session_group_name"
    status = 400


class SessionGroupNameConflict(SessionManagementError):  # noqa: N818
    """A group with the same normalized name already exists in this scope."""

    code = "invalid_session_group_name"
    status = 409


class SessionNotFound(SessionManagementError):  # noqa: N818
    code = "session_not_found"
    status = 404


class SessionGroupNotFound(SessionManagementError):  # noqa: N818
    code = "session_group_not_found"
    status = 404


class SessionVersionConflict(SessionManagementError):  # noqa: N818
    code = "session_version_conflict"
    status = 409


class SessionGroupVersionConflict(SessionManagementError):  # noqa: N818
    code = "session_group_version_conflict"
    status = 409


class SessionNotArchived(SessionManagementError):  # noqa: N818
    """A delete-required operation found a non-archived session."""

    code = "session_not_archived"
    status = 409


class SessionArchived(SessionManagementError):  # noqa: N818
    """A management action requiring active found an archived session."""

    code = "session_archived"
    status = 409


class SessionDeletePending(SessionManagementError):  # noqa: N818
    """The session is in the deleting state; only a delete retry may proceed."""

    code = "session_delete_pending"
    status = 409


class SessionBusy(SessionManagementError):  # noqa: N818
    """The Node reports an in-flight/queued run; delete was not performed."""

    code = "session_busy"
    status = 409


class SessionTranscriptMissing(SessionManagementError):  # noqa: N818
    code = "session_transcript_missing"
    status = 410


class SessionTranscriptCorrupt(SessionManagementError):  # noqa: N818
    code = "session_transcript_corrupt"
    status = 422


class SessionIncompatible(SessionManagementError):  # noqa: N818
    code = "session_incompatible"
    status = 422


class CatalogUnavailable(SessionManagementError):  # noqa: N818
    code = "catalog_unavailable"
    status = 503


class RuntimeUnavailable(SessionManagementError):  # noqa: N818
    """Runtime/Node unreachable; a delete path did not execute and is retryable."""

    code = "runtime_unavailable"
    status = 503


class SessionDeleteFailed(SessionManagementError):  # noqa: N818
    """Transcript file deletion failed; the session stays deleting and is retryable."""

    code = "session_delete_failed"
    status = 503


class ArchivedClearIncomplete(SessionManagementError):  # noqa: N818
    """Some archived sessions were not confirmed deleted and are archived again."""

    code = "archived_clear_incomplete"
    status = 409

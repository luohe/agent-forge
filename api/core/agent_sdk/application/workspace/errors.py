from __future__ import annotations


class WorkspaceError(Exception):
    """Base fault for Workspace file operations."""


class WorkspaceInvalidPath(WorkspaceError):  # noqa: N818
    """The requested relative path is malformed or escapes the Workspace."""


class WorkspaceRootOperationForbidden(WorkspaceError):  # noqa: N818
    """The Workspace root cannot be mutated by an entry operation."""


class WorkspaceEntryNotFound(WorkspaceError):  # noqa: N818
    """The requested entry does not exist."""


class WorkspaceNotAFile(WorkspaceError):  # noqa: N818
    """The requested entry is not a regular file."""


class WorkspaceNotADirectory(WorkspaceError):  # noqa: N818
    """The requested entry is not a directory."""


class WorkspaceEntryTypeConflict(WorkspaceError):  # noqa: N818
    """The requested operation conflicts with the entry type."""


class WorkspaceDestinationExists(WorkspaceError):  # noqa: N818
    """The destination already exists and overwrite was not requested."""


class WorkspaceDirectoryNotEmpty(WorkspaceError):  # noqa: N818
    """A non-empty directory requires an explicit recursive delete."""


class WorkspaceInvalidMove(WorkspaceError):  # noqa: N818
    """The requested move would create an invalid directory relationship."""


class WorkspaceOperationTooLarge(WorkspaceError):  # noqa: N818
    """The operation exceeded its configured work budget."""


class WorkspaceFileTooLarge(WorkspaceError):  # noqa: N818
    """A single file exceeded the configured content-size limit."""


class WorkspaceOperationUnsupported(WorkspaceError):  # noqa: N818
    """The active storage backend cannot provide the requested semantics."""


class WorkspaceIOConflict(WorkspaceError):  # noqa: N818
    """The entry changed concurrently while an operation was in progress."""


class WorkspaceRevisionConflict(WorkspaceError):  # noqa: N818
    """The file revision no longer matches the caller's expected revision."""

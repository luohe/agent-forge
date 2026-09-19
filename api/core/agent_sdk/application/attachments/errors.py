from __future__ import annotations


class AttachmentError(Exception):
    """Base fault for temporary attachment operations."""


class AttachmentInvalid(AttachmentError):  # noqa: N818
    """The attachment identity, type, encoding, or content is invalid."""


class AttachmentTooLarge(AttachmentError):  # noqa: N818
    """The attachment exceeds its type-specific resource limit."""


class AttachmentNotFound(AttachmentError):  # noqa: N818
    """The requested transcript attachment is not available on the current chain."""


class AttachmentUnsupported(AttachmentError):  # noqa: N818
    """The requested transcript block or source type is unsupported."""


class AttachmentLimitExceeded(AttachmentError):  # noqa: N818
    """A message exceeds its attachment count or encoded-size budget."""


class AttachmentConflict(AttachmentError):  # noqa: N818
    """The upload identifier or destination already exists."""


class AttachmentIOError(AttachmentError):
    """The attachment could not be persisted or cleaned safely."""


class AttachmentUploadNotFound(AttachmentError):  # noqa: N818
    """The temporary upload is absent, expired, or outside the caller's scope."""


class AttachmentUploadNotReady(AttachmentError):  # noqa: N818
    """The temporary upload cannot currently be claimed or completed."""


class AttachmentStateUnavailable(AttachmentError):  # noqa: N818
    """The authoritative temporary-upload state is unavailable."""

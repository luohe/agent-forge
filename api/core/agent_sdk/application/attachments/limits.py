from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import TYPE_CHECKING

from core.agent_sdk.application.attachments.errors import AttachmentLimitExceeded

if TYPE_CHECKING:
    from collections.abc import Sequence

    from core.agent_sdk.application.attachments.contracts import AttachmentKind, ValidatedAttachment


@dataclass(frozen=True, slots=True)
class AttachmentLimits:
    max_attachments_per_message: int = 5
    max_image_bytes: int = 7 * 1024 * 1024
    max_image_dimension: int = 8000
    max_pdf_bytes: int = 15 * 1024 * 1024
    max_pdf_pages: int = 100
    max_text_bytes: int = 256 * 1024
    max_encoded_attachments_bytes: int = 24 * 1024 * 1024
    upload_ttl_seconds: int = 60 * 60
    upload_timeout_seconds: int = 5 * 60


def encoded_size(kind: AttachmentKind, size: int) -> int:
    from core.agent_sdk.application.attachments.contracts import AttachmentKind

    if kind is AttachmentKind.TEXT:
        return size
    return 4 * ceil(size / 3)


def validate_message_attachments(
    attachments: Sequence[ValidatedAttachment], limits: AttachmentLimits
) -> None:
    upload_ids = [attachment.upload_id for attachment in attachments]
    if len(upload_ids) > limits.max_attachments_per_message or len(upload_ids) != len(set(upload_ids)):
        raise AttachmentLimitExceeded("attachment count or uniqueness limit exceeded")
    total = sum(encoded_size(attachment.kind, attachment.size) for attachment in attachments)
    if total > limits.max_encoded_attachments_bytes:
        raise AttachmentLimitExceeded("encoded attachment size limit exceeded")

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath

from core.agent_sdk.application.attachments.errors import AttachmentInvalid
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

_SAFE_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_UPLOAD_ID = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class AttachmentKind(StrEnum):
    IMAGE = "image"
    PDF = "pdf"
    TEXT = "text"


class AttachmentUploadStatus(StrEnum):
    UPLOADING = "uploading"
    READY = "ready"
    CLAIMED = "claimed"
    CONSUMED = "consumed"


@dataclass(frozen=True, slots=True)
class AttachmentScope:
    tenant_id: str
    app_id: str
    runtime_role: RuntimeRole

    def __post_init__(self) -> None:
        if not _SAFE_COMPONENT.fullmatch(self.tenant_id) or not _SAFE_COMPONENT.fullmatch(self.app_id):
            raise AttachmentInvalid("attachment scope is invalid")


@dataclass(frozen=True, slots=True)
class ValidatedAttachment:
    upload_id: str
    scope: AttachmentScope
    relative_path: str
    original_name: str
    kind: AttachmentKind
    media_type: str
    size: int
    sha256: str
    width: int | None = None
    height: int | None = None

    def __post_init__(self) -> None:
        expected = f"attachments/tmp/{self.upload_id}/payload"
        path = PurePosixPath(self.relative_path)
        if (
            not _UPLOAD_ID.fullmatch(self.upload_id)
            or path.is_absolute()
            or path.as_posix() != expected
            or not _SHA256.fullmatch(self.sha256)
            or self.size < 0
        ):
            raise AttachmentInvalid("validated attachment metadata is invalid")
        if self.kind is AttachmentKind.IMAGE:
            if self.width is None or self.height is None or self.width < 1 or self.height < 1:
                raise AttachmentInvalid("validated image dimensions are invalid")
        elif self.width is not None or self.height is not None:
            raise AttachmentInvalid("non-image attachment cannot have dimensions")


@dataclass(frozen=True, slots=True)
class ClaimedAttachmentBatch:
    claim_id: str
    client_message_id: str
    attachments: tuple[ValidatedAttachment, ...]

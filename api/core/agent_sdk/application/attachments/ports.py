from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol

from core.agent_sdk.application.attachments.contracts import AttachmentScope, ValidatedAttachment


class AttachmentFileStore(Protocol):
    def save(
        self,
        *,
        scope: AttachmentScope,
        upload_id: str,
        original_name: str,
        declared_media_type: str,
        chunks: Iterable[bytes],
    ) -> ValidatedAttachment: ...

    def read(self, attachment: ValidatedAttachment) -> bytes: ...

    def delete(self, attachment: ValidatedAttachment) -> None: ...

    def cleanup_orphans(
        self,
        *,
        older_than: float,
        now: float,
        has_active_record: Callable[[AttachmentScope, str], bool],
    ) -> tuple[str, ...]: ...


class AttachmentUploadRecordPort(Protocol):
    def has_active_record(self, scope: AttachmentScope, upload_id: str) -> bool: ...

from __future__ import annotations

import pytest

from core.agent_sdk.application.attachments.contracts import AttachmentKind, AttachmentScope, ValidatedAttachment
from core.agent_sdk.application.attachments.errors import AttachmentInvalid, AttachmentLimitExceeded
from core.agent_sdk.application.attachments.limits import AttachmentLimits, encoded_size, validate_message_attachments
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole


def test_scope_rejects_path_material() -> None:
    with pytest.raises(AttachmentInvalid):
        AttachmentScope(tenant_id="tenant", app_id="../app", runtime_role=RuntimeRole.PREVIEW)


def test_encoded_size_uses_base64_for_binary_and_utf8_bytes_for_text() -> None:
    assert encoded_size(AttachmentKind.IMAGE, 4) == 8
    assert encoded_size(AttachmentKind.PDF, 4) == 8
    assert encoded_size(AttachmentKind.TEXT, 4) == 4


def test_message_limits_reject_duplicate_ids_count_and_encoded_total() -> None:
    scope = AttachmentScope(tenant_id="tenant", app_id="app", runtime_role=RuntimeRole.PUBLISHED)
    attachment = ValidatedAttachment(
        upload_id="a" * 32,
        scope=scope,
        relative_path="attachments/tmp/" + "a" * 32 + "/payload",
        original_name="a.png",
        kind=AttachmentKind.IMAGE,
        media_type="image/png",
        size=4,
        sha256="0" * 64,
        width=1,
        height=1,
    )

    with pytest.raises(AttachmentLimitExceeded):
        validate_message_attachments([attachment, attachment], AttachmentLimits(max_attachments_per_message=5))
    with pytest.raises(AttachmentLimitExceeded):
        validate_message_attachments([attachment], AttachmentLimits(max_encoded_attachments_bytes=7))

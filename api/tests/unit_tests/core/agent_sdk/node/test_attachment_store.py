from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path

import pytest
from PIL import Image

from core.agent_sdk.application.attachments.contracts import AttachmentKind, AttachmentScope
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentTooLarge,
)
from core.agent_sdk.application.attachments.limits import AttachmentLimits
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.attachment_store import NodeAttachmentStore


@pytest.fixture
def scope() -> AttachmentScope:
    return AttachmentScope(tenant_id="tenant", app_id="app", runtime_role=RuntimeRole.PREVIEW)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "preview" / "app"
    path.mkdir(parents=True)
    return path


def image_bytes(image_format: str = "PNG", *, width: int = 2, height: int = 3) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(output, image_format)
    return output.getvalue()


def png_bytes(*, width: int = 2, height: int = 3) -> bytes:
    return image_bytes(width=width, height=height)


def minimal_pdf(*, pages: int = 1) -> bytes:
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", f"<< /Type /Pages /Count {pages} /Kids [] >>".encode()]
    body = b"%PDF-1.4\n" + b"".join(
        f"{index} 0 obj\n".encode() + value + b"\nendobj\n" for index, value in enumerate(objects, 1)
    )
    return body + b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"


def test_writes_part_then_atomically_renames_valid_image(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    upload_id = "a" * 32

    result = store.save(
        scope=scope,
        upload_id=upload_id,
        original_name="photo.png",
        declared_media_type="image/png",
        chunks=[png_bytes()],
    )

    upload_dir = root / "attachments" / "tmp" / upload_id
    assert result.kind is AttachmentKind.IMAGE
    assert (result.width, result.height) == (2, 3)
    assert result.relative_path == f"attachments/tmp/{upload_id}/payload"
    assert (upload_dir / "payload").is_file()
    assert result.size == len(png_bytes())
    assert result.sha256 == hashlib.sha256(png_bytes()).hexdigest()
    assert not (upload_dir / ".part").exists()


@pytest.mark.parametrize(
    ("extension", "media_type", "image_format"),
    [("jpg", "image/jpeg", "JPEG"), ("webp", "image/webp", "WEBP"), ("gif", "image/gif", "GIF")],
)
def test_accepts_supported_image_formats(
    root: Path, scope: AttachmentScope, extension: str, media_type: str, image_format: str
) -> None:
    result = NodeAttachmentStore(root=root, scope=scope).save(
        scope=scope,
        upload_id=(extension[0] * 32),
        original_name=f"photo.{extension}",
        declared_media_type=media_type,
        chunks=[image_bytes(image_format)],
    )

    assert result.kind is AttachmentKind.IMAGE
    assert result.media_type == media_type


@pytest.mark.parametrize(
    ("name", "media_type"),
    [
        ("data.csv", "text/csv"),
        ("page.html", "text/html"),
        ("script.js", "text/javascript"),
        ("readme.md", "text/markdown"),
        ("document.xml", "application/xml"),
        ("config.yaml", "application/yaml"),
    ],
)
def test_accepts_standard_media_types_for_utf8_text(
    root: Path, scope: AttachmentScope, name: str, media_type: str
) -> None:
    result = NodeAttachmentStore(root=root, scope=scope).save(
        scope=scope,
        upload_id=hashlib.sha256(name.encode()).hexdigest(),
        original_name=name,
        declared_media_type=media_type,
        chunks=["你好".encode()],
    )

    assert result.kind is AttachmentKind.TEXT
    assert result.media_type == media_type


def test_accepts_pdf_and_utf8_text(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)

    pdf = store.save(
        scope=scope,
        upload_id="7" * 32,
        original_name="report.pdf",
        declared_media_type="application/pdf",
        chunks=[minimal_pdf()],
    )
    text = store.save(
        scope=scope,
        upload_id="8" * 32,
        original_name="../说明.md",
        declared_media_type="text/plain",
        chunks=["你好".encode()],
    )

    assert pdf.kind is AttachmentKind.PDF
    assert text.kind is AttachmentKind.TEXT
    assert text.original_name == "../说明.md"
    assert text.relative_path == f"attachments/tmp/{'8' * 32}/payload"


def test_streaming_limit_removes_partial_file(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope, limits=AttachmentLimits(max_text_bytes=4))
    upload_id = "b" * 32

    with pytest.raises(AttachmentTooLarge):
        store.save(
            scope=scope,
            upload_id=upload_id,
            original_name="note.txt",
            declared_media_type="text/plain",
            chunks=[b"123", b"45"],
        )

    assert not (root / "attachments" / "tmp" / upload_id).exists()


@pytest.mark.parametrize(
    ("name", "media_type", "content"),
    [
        ("fake.png", "image/png", b"not an image"),
        ("note.txt", "text/plain", b"\xff"),
        ("file.pdf", "application/pdf", b"not a pdf"),
        ("note.txt", "application/pdf", b"hello"),
        ("note.txt", "text/html", b"hello"),
        ("vector.svg", "image/svg+xml", b"<svg/>"),
        ("fake.png", "image/png", image_bytes("JPEG")),
    ],
)
def test_rejects_extension_mime_and_content_mismatches(
    root: Path, scope: AttachmentScope, name: str, media_type: str, content: bytes
) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    with pytest.raises(AttachmentInvalid):
        store.save(
            scope=scope,
            upload_id="c" * 32,
            original_name=name,
            declared_media_type=media_type,
            chunks=[content],
        )


def test_validates_pdf_page_limit_without_trusting_filename(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope, limits=AttachmentLimits(max_pdf_pages=0))
    with pytest.raises(AttachmentTooLarge):
        store.save(
            scope=scope,
            upload_id="d" * 32,
            original_name="report.pdf",
            declared_media_type="application/pdf",
            chunks=[minimal_pdf()],
        )


def test_validates_image_dimensions(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope, limits=AttachmentLimits(max_image_dimension=1))
    with pytest.raises(AttachmentTooLarge):
        store.save(
            scope=scope,
            upload_id="e" * 32,
            original_name="photo.png",
            declared_media_type="image/png",
            chunks=[png_bytes(width=2, height=1)],
        )


def test_rejects_unsafe_ids_existing_destination_and_symlink(
    root: Path, scope: AttachmentScope, tmp_path: Path
) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    with pytest.raises(AttachmentInvalid):
        store.save(
            scope=scope,
            upload_id="../escape",
            original_name="note.txt",
            declared_media_type="text/plain",
            chunks=[b"hello"],
        )

    upload_id = "f" * 32
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, root / "attachments", target_is_directory=True)
    with pytest.raises(AttachmentInvalid):
        store.save(
            scope=scope,
            upload_id=upload_id,
            original_name="note.txt",
            declared_media_type="text/plain",
            chunks=[b"hello"],
        )


def test_rejects_scope_mismatch_and_non_bytes_chunks(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    other_scope = AttachmentScope(tenant_id="other", app_id="app", runtime_role=RuntimeRole.PREVIEW)
    with pytest.raises(AttachmentInvalid):
        store.save(
            scope=other_scope,
            upload_id="9" * 32,
            original_name="note.txt",
            declared_media_type="text/plain",
            chunks=[b"hello"],
        )
    with pytest.raises(AttachmentInvalid):
        store.save(
            scope=scope,
            upload_id="0" * 32,
            original_name="note.txt",
            declared_media_type="text/plain",
            chunks=["hello"],  # type: ignore[list-item]
        )


def test_rejects_reuse_of_upload_id(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    kwargs = {
        "scope": scope,
        "upload_id": "1" * 32,
        "original_name": "note.txt",
        "declared_media_type": "text/plain",
        "chunks": [b"hello"],
    }
    store.save(**kwargs)
    with pytest.raises(AttachmentConflict):
        store.save(**kwargs)


def test_cleans_only_expired_orphans_without_active_record(root: Path, scope: AttachmentScope) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    old_id, active_id, fresh_id = "2" * 32, "3" * 32, "4" * 32
    for upload_id in (old_id, active_id, fresh_id):
        path = root / "attachments" / "tmp" / upload_id
        path.mkdir(parents=True)
        (path / (".part" if upload_id == old_id else "payload")).write_bytes(b"x")
    os.utime(root / "attachments" / "tmp" / old_id, (1, 1))
    os.utime(root / "attachments" / "tmp" / active_id, (1, 1))

    removed = store.cleanup_orphans(
        older_than=100,
        now=200,
        has_active_record=lambda candidate_scope, upload_id: candidate_scope == scope and upload_id == active_id,
    )

    assert removed == (old_id,)
    assert not (root / "attachments" / "tmp" / old_id).exists()
    assert (root / "attachments" / "tmp" / active_id).exists()
    assert (root / "attachments" / "tmp" / fresh_id).exists()


def test_cleanup_ignores_uncontrolled_entries(root: Path, scope: AttachmentScope, tmp_path: Path) -> None:
    store = NodeAttachmentStore(root=root, scope=scope)
    temporary_root = root / "attachments" / "tmp"
    temporary_root.mkdir(parents=True)
    invalid = temporary_root / "not-an-upload"
    invalid.mkdir()
    outside = tmp_path / "outside-cleanup"
    outside.mkdir()
    symlink_id = "5" * 32
    os.symlink(outside, temporary_root / symlink_id, target_is_directory=True)
    os.utime(invalid, (1, 1))

    removed = store.cleanup_orphans(older_than=100, now=200, has_active_record=lambda _scope, _id: False)

    assert removed == ()
    assert invalid.is_dir()
    assert (temporary_root / symlink_id).is_symlink()
    assert outside.is_dir()

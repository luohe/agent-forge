from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import stat
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import pypdfium2  # type: ignore[import-untyped]
from PIL import Image, UnidentifiedImageError

from core.agent_sdk.application.attachments.contracts import AttachmentKind, AttachmentScope, ValidatedAttachment
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentIOError,
    AttachmentTooLarge,
)
from core.agent_sdk.application.attachments.limits import AttachmentLimits

_OPEN_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
_UPLOAD_ID = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_IMAGE_MEDIA_TYPES = {
    ".gif": ("image/gif", "GIF"),
    ".jpeg": ("image/jpeg", "JPEG"),
    ".jpg": ("image/jpeg", "JPEG"),
    ".png": ("image/png", "PNG"),
    ".webp": ("image/webp", "WEBP"),
}
_TEXT_MEDIA_TYPES = {
    ".css": frozenset({"text/css", "text/plain"}),
    ".csv": frozenset({"text/csv", "text/plain"}),
    ".html": frozenset({"text/html", "text/plain"}),
    ".js": frozenset({"text/javascript", "text/plain"}),
    ".json": frozenset({"application/json", "text/plain"}),
    ".jsx": frozenset({"text/plain"}),
    ".log": frozenset({"text/plain"}),
    ".md": frozenset({"text/markdown", "text/plain"}),
    ".py": frozenset({"text/plain"}),
    ".ts": frozenset({"text/plain"}),
    ".tsx": frozenset({"text/plain"}),
    ".txt": frozenset({"text/plain"}),
    ".xml": frozenset({"application/xml", "text/plain"}),
    ".yaml": frozenset({"application/yaml", "text/plain"}),
    ".yml": frozenset({"application/yaml", "text/plain"}),
}


class NodeAttachmentStore:
    """Secure POSIX-backed storage for one app and runtime-role attachment scope."""

    def __init__(
        self,
        *,
        root: Path,
        scope: AttachmentScope,
        limits: AttachmentLimits | None = None,
    ) -> None:
        root_stat = os.lstat(root)
        if stat.S_ISLNK(root_stat.st_mode) or not stat.S_ISDIR(root_stat.st_mode):
            raise AttachmentInvalid("attachment root must be a real directory")
        self.root = root
        self._scope = scope
        self._limits = limits or AttachmentLimits()
        self._root_fd = os.open(root, _OPEN_DIRECTORY_FLAGS)
        try:
            opened = os.fstat(self._root_fd)
            if (root_stat.st_dev, root_stat.st_ino) != (opened.st_dev, opened.st_ino):
                raise AttachmentIOError("attachment root changed while opening")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> NodeAttachmentStore:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        root_fd = getattr(self, "_root_fd", -1)
        if root_fd >= 0:
            os.close(root_fd)
            self._root_fd = -1

    def save(
        self,
        *,
        scope: AttachmentScope,
        upload_id: str,
        original_name: str,
        declared_media_type: str,
        chunks: Iterable[bytes],
    ) -> ValidatedAttachment:
        self._validate_scope_and_id(scope, upload_id)
        kind, expected_format = self._classify(original_name, declared_media_type)
        maximum = self._maximum_size(kind)
        deadline = time.monotonic() + self._limits.upload_timeout_seconds

        with self._tmp_fd(create=True) as tmp_fd:
            try:
                os.mkdir(upload_id, 0o700, dir_fd=tmp_fd)
            except FileExistsError as error:
                raise AttachmentConflict("upload identifier already exists") from error
            except OSError as error:
                raise AttachmentIOError("upload directory could not be created") from error
            try:
                result = self._write_and_validate(
                    tmp_fd=tmp_fd,
                    upload_id=upload_id,
                    scope=scope,
                    original_name=original_name,
                    declared_media_type=declared_media_type,
                    chunks=chunks,
                    kind=kind,
                    expected_format=expected_format,
                    maximum=maximum,
                    deadline=deadline,
                )
                self._sync_directory(tmp_fd)
                return result
            except BaseException:
                self._remove_upload_directory(tmp_fd, upload_id)
                raise

    def read(self, attachment: ValidatedAttachment) -> bytes:
        self._validate_scope_and_id(attachment.scope, attachment.upload_id)
        with self._tmp_fd(create=False) as tmp_fd:
            upload_fd = os.open(attachment.upload_id, _OPEN_DIRECTORY_FLAGS, dir_fd=tmp_fd)
            try:
                file_fd = os.open("payload", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=upload_fd)
                try:
                    data = self._read_all(file_fd)
                finally:
                    os.close(file_fd)
            finally:
                os.close(upload_fd)
        if len(data) != attachment.size or hashlib.sha256(data).hexdigest() != attachment.sha256:
            raise AttachmentInvalid("attachment payload no longer matches validated metadata")
        return data

    def delete(self, attachment: ValidatedAttachment) -> None:
        self._validate_scope_and_id(attachment.scope, attachment.upload_id)
        with self._tmp_fd(create=False) as tmp_fd:
            self._remove_upload_directory(tmp_fd, attachment.upload_id)
            self._sync_directory(tmp_fd)

    def cleanup_orphans(
        self,
        *,
        older_than: float,
        now: float,
        has_active_record: Callable[[AttachmentScope, str], bool],
    ) -> tuple[str, ...]:
        if older_than < 0:
            raise ValueError("older_than must be non-negative")
        try:
            context = self._tmp_fd(create=False)
            with context as tmp_fd:
                removed: list[str] = []
                for upload_id in os.listdir(tmp_fd):
                    if not _UPLOAD_ID.fullmatch(upload_id):
                        continue
                    try:
                        result = os.stat(upload_id, dir_fd=tmp_fd, follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if not stat.S_ISDIR(result.st_mode) or result.st_mtime > now - older_than:
                        continue
                    if has_active_record(self._scope, upload_id):
                        continue
                    self._remove_upload_directory(tmp_fd, upload_id)
                    removed.append(upload_id)
                if removed:
                    self._sync_directory(tmp_fd)
                return tuple(sorted(removed))
        except FileNotFoundError:
            return ()

    def _write_and_validate(
        self,
        *,
        tmp_fd: int,
        upload_id: str,
        scope: AttachmentScope,
        original_name: str,
        declared_media_type: str,
        chunks: Iterable[bytes],
        kind: AttachmentKind,
        expected_format: str | None,
        maximum: int,
        deadline: float,
    ) -> ValidatedAttachment:
        upload_fd = os.open(upload_id, _OPEN_DIRECTORY_FLAGS, dir_fd=tmp_fd)
        try:
            file_fd = os.open(
                ".part",
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
                dir_fd=upload_fd,
            )
            try:
                size, digest = self._write_chunks(file_fd, chunks, maximum, deadline)
                os.fsync(file_fd)
                width, height = self._validate_content(file_fd, kind, expected_format)
            finally:
                os.close(file_fd)
            os.replace(".part", "payload", src_dir_fd=upload_fd, dst_dir_fd=upload_fd)
            self._sync_directory(upload_fd)
        finally:
            os.close(upload_fd)

        return ValidatedAttachment(
            upload_id=upload_id,
            scope=scope,
            relative_path=f"attachments/tmp/{upload_id}/payload",
            original_name=original_name,
            kind=kind,
            media_type=declared_media_type,
            size=size,
            sha256=digest,
            width=width,
            height=height,
        )

    @staticmethod
    def _write_chunks(file_fd: int, chunks: Iterable[bytes], maximum: int, deadline: float) -> tuple[int, str]:
        digest = hashlib.sha256()
        size = 0
        for chunk in chunks:
            if time.monotonic() > deadline:
                raise AttachmentIOError("attachment upload timed out")
            if not isinstance(chunk, bytes):
                raise AttachmentInvalid("attachment chunks must be bytes")
            size += len(chunk)
            if size > maximum:
                raise AttachmentTooLarge("attachment exceeds its file-size limit")
            digest.update(chunk)
            view = memoryview(chunk)
            written = 0
            while written < len(view):
                written += os.write(file_fd, view[written:])
        return size, digest.hexdigest()

    def _validate_content(
        self, file_fd: int, kind: AttachmentKind, expected_format: str | None
    ) -> tuple[int | None, int | None]:
        os.lseek(file_fd, 0, os.SEEK_SET)
        if kind is AttachmentKind.TEXT:
            try:
                self._read_all(file_fd).decode("utf-8", errors="strict")
            except UnicodeDecodeError as error:
                raise AttachmentInvalid("text attachment is not valid UTF-8") from error
            return None, None
        if kind is AttachmentKind.PDF:
            content = self._read_all(file_fd)
            if not content.startswith(b"%PDF-"):
                raise AttachmentInvalid("attachment is not a PDF")
            try:
                document = pypdfium2.PdfDocument(content)
                try:
                    pages = len(document)
                finally:
                    document.close()
            except Exception as error:
                raise AttachmentInvalid("attachment is not a valid PDF") from error
            if pages > self._limits.max_pdf_pages:
                raise AttachmentTooLarge("PDF exceeds its page limit")
            return None, None

        try:
            with os.fdopen(os.dup(file_fd), "rb") as source, Image.open(source) as image:
                image_format = image.format
                width, height = image.size
                image.verify()
            os.lseek(file_fd, 0, os.SEEK_SET)
            with os.fdopen(os.dup(file_fd), "rb") as source, Image.open(source) as image:
                if image.getexif().get(274) in {5, 6, 7, 8}:
                    width, height = height, width
        except (OSError, UnidentifiedImageError) as error:
            raise AttachmentInvalid("attachment is not a valid image") from error
        if image_format != expected_format:
            raise AttachmentInvalid("image content does not match its media type")
        if max(width, height) > self._limits.max_image_dimension:
            raise AttachmentTooLarge("image exceeds its dimension limit")
        return width, height

    @staticmethod
    def _read_all(file_fd: int) -> bytes:
        chunks: list[bytes] = []
        while chunk := os.read(file_fd, 65_536):
            chunks.append(chunk)
        return b"".join(chunks)

    def _validate_scope_and_id(self, scope: AttachmentScope, upload_id: str) -> None:
        if scope != self._scope:
            raise AttachmentInvalid("attachment scope does not match the store scope")
        if not _UPLOAD_ID.fullmatch(upload_id):
            raise AttachmentInvalid("upload identifier is invalid")

    @staticmethod
    def _classify(original_name: str, declared_media_type: str) -> tuple[AttachmentKind, str | None]:
        if not original_name or "\x00" in original_name:
            raise AttachmentInvalid("attachment filename is invalid")
        extension = Path(original_name).suffix.lower()
        if extension in _IMAGE_MEDIA_TYPES:
            media_type, image_format = _IMAGE_MEDIA_TYPES[extension]
            if declared_media_type != media_type:
                raise AttachmentInvalid("attachment extension and media type do not match")
            return AttachmentKind.IMAGE, image_format
        if extension == ".pdf" and declared_media_type == "application/pdf":
            return AttachmentKind.PDF, None
        if declared_media_type in _TEXT_MEDIA_TYPES.get(extension, ()):
            return AttachmentKind.TEXT, None
        raise AttachmentInvalid("attachment type is not supported")

    def _maximum_size(self, kind: AttachmentKind) -> int:
        if kind is AttachmentKind.IMAGE:
            return self._limits.max_image_bytes
        if kind is AttachmentKind.PDF:
            return self._limits.max_pdf_bytes
        return self._limits.max_text_bytes

    @contextlib.contextmanager
    def _tmp_fd(self, *, create: bool) -> Iterator[int]:
        current = os.dup(self._root_fd)
        try:
            for component in ("attachments", "tmp"):
                if create:
                    try:
                        os.mkdir(component, 0o700, dir_fd=current)
                    except FileExistsError:
                        pass
                try:
                    following = os.open(component, _OPEN_DIRECTORY_FLAGS, dir_fd=current)
                except FileNotFoundError:
                    raise
                except OSError as error:
                    if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                        raise AttachmentInvalid("attachment path contains an unsafe component") from error
                    raise AttachmentIOError("attachment directory could not be opened") from error
                os.close(current)
                current = following
            yield current
        finally:
            os.close(current)

    @staticmethod
    def _remove_upload_directory(tmp_fd: int, upload_id: str) -> None:
        try:
            upload_fd = os.open(upload_id, _OPEN_DIRECTORY_FLAGS, dir_fd=tmp_fd)
        except FileNotFoundError:
            return
        except OSError as error:
            if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                return
            raise AttachmentIOError("upload directory could not be opened for cleanup") from error
        opened = os.fstat(upload_fd)
        try:
            names = os.listdir(upload_fd)
            for name in names:
                result = os.stat(name, dir_fd=upload_fd, follow_symlinks=False)
                if not stat.S_ISREG(result.st_mode) or name not in {".part", "payload"}:
                    raise AttachmentIOError("upload directory contains an unexpected entry")
            for name in names:
                os.unlink(name, dir_fd=upload_fd)
        finally:
            os.close(upload_fd)
        try:
            current = os.stat(upload_id, dir_fd=tmp_fd, follow_symlinks=False)
            if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
                raise AttachmentIOError("upload directory changed during cleanup")
            os.rmdir(upload_id, dir_fd=tmp_fd)
        except FileNotFoundError:
            return
        except OSError as error:
            raise AttachmentIOError("upload directory could not be removed") from error

    @staticmethod
    def _sync_directory(directory_fd: int) -> None:
        try:
            os.fsync(directory_fd)
        except OSError as error:
            if sys.platform == "darwin" and error.errno in {errno.EINVAL, errno.ENOTSUP}:
                return
            raise AttachmentIOError("attachment directory could not be synced") from error

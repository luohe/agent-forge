from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, cast
from urllib.parse import quote

from core.agent_sdk.application.contracts import FileReference, TrustedSessionContext
from extensions.ext_storage import storage as default_storage


class StorageFacade(Protocol):
    def load(self, filename: str, /, *, stream: bool = False) -> bytes: ...


class WorkspaceProviderError(RuntimeError):
    """Base error for materializing tenant upload files."""


class InvalidWorkspacePath(WorkspaceProviderError):  # noqa: N818 - contract name
    """A workspace path escapes its server-owned App root."""


class UploadFileUnavailable(WorkspaceProviderError):  # noqa: N818 - contract name
    """An upload file is missing or outside the trusted owner chain."""


class FilesystemWorkspaceProvider:
    """Materialize authorized Dify uploads inside an App-owned workspace."""

    def __init__(
        self,
        storage: StorageFacade | None = None,
        upload_file_lookup: Callable[[str], Any | None] | None = None,
        *,
        root: Path = Path("/data/workspaces"),
        scope_validator: Callable[[TrustedSessionContext], None],
        operation_timeout: float = 30,
    ) -> None:
        self._storage = storage or cast(StorageFacade, default_storage)
        self._upload_file_lookup = upload_file_lookup or _lookup_upload_file
        self._root = root
        self._scope_validator = scope_validator
        self._operation_timeout = operation_timeout

    async def prepare_file(self, context: TrustedSessionContext, upload_file_id: str) -> FileReference:
        def prepare_sync() -> FileReference:
            self._validate(context)
            upload = self._upload_file_lookup(upload_file_id)
            if upload is None or not _belongs_to(upload, context, upload_file_id):
                raise UploadFileUnavailable("Upload file is unavailable for this session owner")
            name = _safe_filename(upload.name)
            relative_path = f"uploads/{quote(upload_file_id, safe='')}/{name}"
            self.resolve_relative_path(context, relative_path)
            self._validate(context)
            content = self._storage.load(upload.key, stream=False)
            workspace = self.workspace_root(context)
            _write_workspace_file(
                workspace,
                relative_path,
                content,
                before_write=lambda: self._validate(context),
            )
            return FileReference(upload_file_id=upload_file_id, name=name, workspace_path=relative_path)

        try:
            return await asyncio.wait_for(asyncio.to_thread(prepare_sync), timeout=self._operation_timeout)
        except TimeoutError as exc:
            raise WorkspaceProviderError("Workspace file preparation timed out") from exc

    def workspace_root(self, context: TrustedSessionContext) -> Path:
        self._validate(context)
        root = self._root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        app_segment = quote(context.app_id, safe="")
        workspace_entry = root / app_segment
        if workspace_entry.is_symlink():
            raise InvalidWorkspacePath("App workspace must not be a symlink")
        workspace_entry.mkdir(mode=0o700, exist_ok=True)
        workspace = workspace_entry.resolve()
        if not workspace.is_relative_to(root) or workspace == root:
            raise InvalidWorkspacePath("App workspace escapes the configured root")
        return workspace

    def resolve_relative_path(self, context: TrustedSessionContext, relative_path: str) -> Path:
        self._validate(context)
        candidate_path = Path(relative_path)
        if candidate_path.is_absolute() or ".." in candidate_path.parts or "\\" in relative_path:
            raise InvalidWorkspacePath("Workspace path must be relative and traversal-free")
        root = self.workspace_root(context)
        candidate = (root / candidate_path).resolve()
        if not candidate.is_relative_to(root) or candidate == root:
            raise InvalidWorkspacePath("Workspace path escapes the App workspace")
        return candidate

    def _validate(self, context: TrustedSessionContext) -> None:
        self._scope_validator(context)


def _write_workspace_file(
    workspace: Path,
    relative_path: str,
    content: bytes,
    *,
    before_write: Callable[[], None],
) -> None:
    parts = Path(relative_path).parts
    before_write()
    try:
        directory_fd = os.open(workspace, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise InvalidWorkspacePath("App workspace became an unsafe filesystem entry") from exc
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, mode=0o700, dir_fd=directory_fd)
            except FileExistsError:
                pass
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = next_fd
        file_fd = os.open(
            parts[-1],
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_fd,
        )
        try:
            with os.fdopen(file_fd, "wb", closefd=False) as destination:
                destination.write(content)
                destination.flush()
                os.fsync(destination.fileno())
        finally:
            os.close(file_fd)
    except OSError as exc:
        raise InvalidWorkspacePath("Workspace path contains an unsafe filesystem entry") from exc
    finally:
        os.close(directory_fd)


def _lookup_upload_file(upload_file_id: str) -> Any | None:
    from models.engine import db
    from models.model import UploadFile

    return db.session.get(UploadFile, upload_file_id)


def _belongs_to(upload: Any, context: TrustedSessionContext, upload_file_id: str) -> bool:
    role = getattr(upload.created_by_role, "value", upload.created_by_role)
    return (
        str(upload.id) == upload_file_id
        and str(upload.tenant_id) == context.tenant_id
        and role == context.owner_type
        and str(upload.created_by) == context.owner_id
        and isinstance(upload.key, str)
        and bool(upload.key)
    )


def _safe_filename(name: Any) -> str:
    if not isinstance(name, str) or not name or name in (".", ".."):
        raise InvalidWorkspacePath("Upload filename is invalid")
    if os.path.basename(name) != name or "/" in name or "\\" in name:
        raise InvalidWorkspacePath("Upload filename contains path separators")
    return name

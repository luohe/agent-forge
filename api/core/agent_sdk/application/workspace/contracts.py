from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath

from core.agent_sdk.application.workspace.errors import WorkspaceInvalidPath, WorkspaceRootOperationForbidden


class WorkspaceEntryKind(StrEnum):
    FILE = "file"
    DIRECTORY = "directory"
    SYMLINK = "symlink"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class WorkspacePath:
    value: str
    parts: tuple[str, ...]

    @classmethod
    def root(cls) -> WorkspacePath:
        return cls(value="", parts=())

    @classmethod
    def parse(cls, raw: str, *, allow_root: bool = False) -> WorkspacePath:
        if not isinstance(raw, str) or "\x00" in raw or "\\" in raw or raw.startswith("/"):
            raise WorkspaceInvalidPath("workspace path is invalid")
        if raw == "":
            if allow_root:
                return cls.root()
            raise WorkspaceRootOperationForbidden("workspace root cannot be mutated")
        raw_parts = raw.split("/")
        if any(part in {"", ".", ".."} for part in raw_parts):
            raise WorkspaceInvalidPath("workspace path is invalid")
        path = PurePosixPath(raw)
        return cls(value=path.as_posix(), parts=tuple(path.parts))

    def child(self, name: str) -> WorkspacePath:
        child = self.parse(name)
        if len(child.parts) != 1:
            raise WorkspaceInvalidPath("workspace child name is invalid")
        return self.parse("/".join((*self.parts, name)))


@dataclass(frozen=True, slots=True)
class WorkspaceEntry:
    path: str
    name: str
    kind: WorkspaceEntryKind
    size: int | None
    mtime_ns: int
    revision: str


@dataclass(frozen=True, slots=True)
class WorkspacePage:
    path: str
    entries: tuple[WorkspaceEntry, ...]
    next_cursor: str | None = None
    truncated: bool = False


@dataclass(frozen=True, slots=True)
class WorkspaceFile:
    entry: WorkspaceEntry
    content: bytes
    truncated: bool


@dataclass(frozen=True, slots=True)
class WorkspaceRawFile:
    content: bytes | None
    media_type: str
    revision: str
    content_disposition: str | None = None
    not_modified: bool = False


@dataclass(frozen=True, slots=True)
class WriteFileCommand:
    path: WorkspacePath
    content: bytes
    mode: int = 0o644
    create_only: bool = False
    expected_revision: str | None = None


@dataclass(frozen=True, slots=True)
class CreateDirectoryCommand:
    path: WorkspacePath
    mode: int = 0o755
    parents: bool = False


@dataclass(frozen=True, slots=True)
class DeleteDirectoryCommand:
    path: WorkspacePath
    recursive: bool = False
    max_entries: int = 10_000


@dataclass(frozen=True, slots=True)
class RenameCommand:
    source: WorkspacePath
    new_name: str
    overwrite: bool = False


@dataclass(frozen=True, slots=True)
class MoveCommand:
    source: WorkspacePath
    destination: WorkspacePath
    overwrite: bool = False

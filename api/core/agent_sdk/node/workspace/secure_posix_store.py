from __future__ import annotations

import contextlib
import ctypes
import errno
import os
import secrets
import stat as stat_module
import sys
from collections.abc import Iterator
from pathlib import Path

from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspaceEntry,
    WorkspaceEntryKind,
    WorkspaceFile,
    WorkspacePage,
    WorkspacePath,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceInvalidMove,
    WorkspaceInvalidPath,
    WorkspaceIOConflict,
    WorkspaceNotADirectory,
    WorkspaceNotAFile,
    WorkspaceOperationTooLarge,
    WorkspaceOperationUnsupported,
    WorkspaceRevisionConflict,
    WorkspaceRootOperationForbidden,
)

_OPEN_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
_RENAME_NOREPLACE = 1


class SecurePosixWorkspaceStore:
    """POSIX Workspace operations anchored to an open root directory descriptor."""

    def __init__(self, *, root: Path, max_scan_entries: int = 10_000, container_uid: int | None = None) -> None:
        root_stat = os.lstat(root)
        if stat_module.S_ISLNK(root_stat.st_mode) or not stat_module.S_ISDIR(root_stat.st_mode):
            raise WorkspaceInvalidPath("workspace root must be a real directory")
        self.root = root
        self._max_scan_entries = max_scan_entries
        self._container_uid = container_uid
        self._root_fd = os.open(root, _OPEN_DIRECTORY_FLAGS)
        try:
            opened = os.fstat(self._root_fd)
            if (root_stat.st_dev, root_stat.st_ino) != (opened.st_dev, opened.st_ino):
                raise WorkspaceIOConflict("workspace root changed while opening")
        except BaseException:
            self.close()
            raise

    def __enter__(self) -> SecurePosixWorkspaceStore:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        root_fd = getattr(self, "_root_fd", -1)
        if root_fd >= 0:
            os.close(root_fd)
            self._root_fd = -1

    @contextlib.contextmanager
    def _directory_fd(self, parts: tuple[str, ...]) -> Iterator[int]:
        current = os.dup(self._root_fd)
        try:
            for part in parts:
                try:
                    following = os.open(part, _OPEN_DIRECTORY_FLAGS, dir_fd=current)
                except FileNotFoundError as error:
                    raise WorkspaceEntryNotFound("workspace entry does not exist") from error
                except (NotADirectoryError, OSError) as error:
                    if isinstance(error, OSError) and error.errno not in {errno.ENOTDIR, errno.ELOOP}:
                        raise
                    raise WorkspaceNotADirectory("workspace path component is not a directory") from error
                os.close(current)
                current = following
            yield current
        finally:
            os.close(current)

    @contextlib.contextmanager
    def _parent_fd(self, path: WorkspacePath) -> Iterator[tuple[int, str]]:
        if not path.parts:
            raise WorkspaceRootOperationForbidden("workspace root cannot be mutated")
        with self._directory_fd(path.parts[:-1]) as parent_fd:
            yield parent_fd, path.parts[-1]

    @staticmethod
    def _kind(mode: int) -> WorkspaceEntryKind:
        if stat_module.S_ISREG(mode):
            return WorkspaceEntryKind.FILE
        if stat_module.S_ISDIR(mode):
            return WorkspaceEntryKind.DIRECTORY
        if stat_module.S_ISLNK(mode):
            return WorkspaceEntryKind.SYMLINK
        return WorkspaceEntryKind.OTHER

    @classmethod
    def _entry(cls, path: str, name: str, result: os.stat_result) -> WorkspaceEntry:
        kind = cls._kind(result.st_mode)
        revision = f"{result.st_dev:x}-{result.st_ino:x}-{result.st_mode:x}-{result.st_size:x}-{result.st_mtime_ns:x}"
        return WorkspaceEntry(
            path=path,
            name=name,
            kind=kind,
            size=result.st_size if kind is WorkspaceEntryKind.FILE else None,
            mtime_ns=result.st_mtime_ns,
            revision=revision,
        )

    @staticmethod
    def _stat_at(parent_fd: int, name: str) -> os.stat_result:
        try:
            return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError as error:
            raise WorkspaceEntryNotFound("workspace entry does not exist") from error

    def stat(self, path: WorkspacePath) -> WorkspaceEntry:
        if not path.parts:
            result = os.fstat(self._root_fd)
            return self._entry("", "", result)
        with self._parent_fd(path) as (parent_fd, name):
            return self._entry(path.value, name, self._stat_at(parent_fd, name))

    def list_dir(self, path: WorkspacePath, *, cursor: str | None = None, limit: int = 200) -> WorkspacePage:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._directory_fd(path.parts) as directory_fd:
            entries: list[WorkspaceEntry] = []
            names = os.listdir(directory_fd)
            if len(names) > self._max_scan_entries:
                raise WorkspaceOperationTooLarge("workspace directory exceeds its scan budget")
            for name in names:
                try:
                    result = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                child_path = f"{path.value}/{name}" if path.value else name
                entries.append(self._entry(child_path, name, result))
        entries.sort(key=self._entry_sort_key)
        if cursor is not None:
            entries = [entry for entry in entries if self._entry_cursor(entry) > cursor]
        truncated = len(entries) > limit
        entries = entries[:limit]
        next_cursor = self._entry_cursor(entries[-1]) if truncated and entries else None
        return WorkspacePage(path=path.value, entries=tuple(entries), next_cursor=next_cursor, truncated=truncated)

    @staticmethod
    def _entry_sort_key(entry: WorkspaceEntry) -> tuple[bool, str, str]:
        return (entry.kind is not WorkspaceEntryKind.DIRECTORY, entry.name.casefold(), entry.name)

    @classmethod
    def _entry_cursor(cls, entry: WorkspaceEntry) -> str:
        is_not_directory, folded, name = cls._entry_sort_key(entry)
        return f"{int(is_not_directory)}\x00{folded}\x00{name}"

    def read_file(self, path: WorkspacePath, *, max_bytes: int) -> WorkspaceFile:
        if max_bytes < 0:
            raise ValueError("max_bytes must be non-negative")
        with self._parent_fd(path) as (parent_fd, name):
            try:
                file_fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW, dir_fd=parent_fd)
            except FileNotFoundError as error:
                raise WorkspaceEntryNotFound("workspace entry does not exist") from error
            except OSError as error:
                if error.errno in {errno.ELOOP, errno.EISDIR}:
                    raise WorkspaceNotAFile("workspace entry is not a regular file") from error
                raise
            try:
                opened = os.fstat(file_fd)
                if not stat_module.S_ISREG(opened.st_mode):
                    raise WorkspaceNotAFile("workspace entry is not a regular file")
                remaining = max_bytes + 1
                chunks: list[bytes] = []
                while remaining:
                    chunk = os.read(file_fd, min(65_536, remaining))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                content = b"".join(chunks)
                current = os.fstat(file_fd)
            finally:
                os.close(file_fd)
        truncated = len(content) > max_bytes
        return WorkspaceFile(
            entry=self._entry(path.value, name, current),
            content=content[:max_bytes],
            truncated=truncated,
        )

    def write_file(self, command: WriteFileCommand) -> WorkspaceEntry:
        with self._parent_fd(command.path) as (parent_fd, name):
            try:
                existing = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
            except FileNotFoundError:
                existing = None
            if existing is not None:
                if command.create_only:
                    raise WorkspaceDestinationExists("workspace destination already exists")
                if not stat_module.S_ISREG(existing.st_mode):
                    raise WorkspaceNotAFile("workspace destination is not a regular file")
            self._require_expected_revision(command, name, existing)

            temporary = f".workspace-tmp-{secrets.token_hex(12)}"
            file_fd = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
                0o600,
                dir_fd=parent_fd,
            )
            try:
                if self._container_uid is not None:
                    os.fchown(file_fd, self._container_uid, self._container_uid)
                view = memoryview(command.content)
                written = 0
                while written < len(view):
                    written += os.write(file_fd, view[written:])
                os.fchmod(file_fd, command.mode & 0o777)
                os.fsync(file_fd)
            except BaseException:
                os.unlink(temporary, dir_fd=parent_fd)
                raise
            finally:
                os.close(file_fd)
            try:
                if command.create_only:
                    self._rename_no_replace(parent_fd, temporary, parent_fd, name)
                else:
                    if command.expected_revision is not None:
                        try:
                            current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
                        except FileNotFoundError:
                            current = None
                        self._require_expected_revision(command, name, current)
                    os.replace(temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                self._sync_directory(parent_fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            return self._entry(command.path.value, name, self._stat_at(parent_fd, name))

    @classmethod
    def _require_expected_revision(cls, command: WriteFileCommand, name: str, existing: os.stat_result | None) -> None:
        if command.expected_revision is None:
            return
        if existing is None or cls._entry(command.path.value, name, existing).revision != command.expected_revision:
            raise WorkspaceRevisionConflict("workspace file revision changed")

    def create_directory(self, command: CreateDirectoryCommand) -> WorkspaceEntry:
        if command.parents:
            raise WorkspaceOperationUnsupported("recursive directory creation is not supported")
        with self._parent_fd(command.path) as (parent_fd, name):
            try:
                os.mkdir(name, command.mode & 0o777, dir_fd=parent_fd)
            except FileExistsError as error:
                raise WorkspaceDestinationExists("workspace destination already exists") from error
            if self._container_uid is not None:
                try:
                    child_fd = os.open(name, _OPEN_DIRECTORY_FLAGS, dir_fd=parent_fd)
                    try:
                        os.fchown(child_fd, self._container_uid, self._container_uid)
                    finally:
                        os.close(child_fd)
                except BaseException:
                    os.rmdir(name, dir_fd=parent_fd)
                    raise
            self._sync_directory(parent_fd)
            return self._entry(command.path.value, name, self._stat_at(parent_fd, name))

    def delete_file(self, path: WorkspacePath) -> None:
        with self._parent_fd(path) as (parent_fd, name):
            result = self._stat_at(parent_fd, name)
            if stat_module.S_ISDIR(result.st_mode) or self._kind(result.st_mode) is WorkspaceEntryKind.OTHER:
                raise WorkspaceNotAFile("workspace entry is not a removable file")
            os.unlink(name, dir_fd=parent_fd)
            self._sync_directory(parent_fd)

    def delete_directory(self, command: DeleteDirectoryCommand) -> None:
        if not command.path.parts:
            raise WorkspaceRootOperationForbidden("workspace root cannot be deleted")
        with self._parent_fd(command.path) as (parent_fd, name):
            result = self._stat_at(parent_fd, name)
            if not stat_module.S_ISDIR(result.st_mode):
                raise WorkspaceNotADirectory("workspace entry is not a directory")
            if not command.recursive:
                try:
                    os.rmdir(name, dir_fd=parent_fd)
                except OSError as error:
                    if error.errno in {errno.ENOTEMPTY, errno.EEXIST}:
                        raise WorkspaceDirectoryNotEmpty("workspace directory is not empty") from error
                    raise
            else:
                budget = [command.max_entries]
                self._remove_tree(parent_fd, name, budget)
            self._sync_directory(parent_fd)

    def _remove_tree(self, parent_fd: int, name: str, budget: list[int]) -> None:
        child_fd = os.open(name, _OPEN_DIRECTORY_FLAGS, dir_fd=parent_fd)
        opened = os.fstat(child_fd)
        try:
            for child_name in os.listdir(child_fd):
                budget[0] -= 1
                if budget[0] < 0:
                    raise WorkspaceOperationTooLarge("recursive delete exceeded its entry budget")
                result = os.stat(child_name, dir_fd=child_fd, follow_symlinks=False)
                if stat_module.S_ISDIR(result.st_mode):
                    self._remove_tree(child_fd, child_name, budget)
                else:
                    os.unlink(child_name, dir_fd=child_fd)
        finally:
            os.close(child_fd)
        current = self._stat_at(parent_fd, name)
        if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
            raise WorkspaceIOConflict("workspace directory changed during recursive delete")
        os.rmdir(name, dir_fd=parent_fd)

    def rename(self, command: RenameCommand) -> WorkspaceEntry:
        if command.overwrite:
            raise WorkspaceOperationUnsupported("overwrite rename is not supported")
        new_name = WorkspacePath.parse(command.new_name)
        if len(new_name.parts) != 1:
            raise WorkspaceInvalidPath("workspace entry name must be a basename")
        new_path = WorkspacePath.parse("/".join((*command.source.parts[:-1], new_name.value)))
        return self._move(command.source, new_path)

    def move(self, command: MoveCommand) -> WorkspaceEntry:
        if command.overwrite:
            raise WorkspaceOperationUnsupported("overwrite move is not supported")
        return self._move(command.source, command.destination)

    def _move(self, source: WorkspacePath, destination: WorkspacePath) -> WorkspaceEntry:
        if not source.parts or not destination.parts:
            raise WorkspaceRootOperationForbidden("workspace root cannot be moved")
        if destination.parts[: len(source.parts)] == source.parts:
            raise WorkspaceInvalidMove("a directory cannot be moved into itself")
        with self._parent_fd(source) as (source_fd, source_name):
            self._stat_at(source_fd, source_name)
            with self._parent_fd(destination) as (destination_fd, destination_name):
                self._rename_no_replace(source_fd, source_name, destination_fd, destination_name)
                self._sync_directory(source_fd)
                if os.fstat(source_fd).st_ino != os.fstat(destination_fd).st_ino:
                    self._sync_directory(destination_fd)
                return self._entry(
                    destination.value,
                    destination_name,
                    self._stat_at(destination_fd, destination_name),
                )

    @staticmethod
    def _rename_no_replace(source_fd: int, source: str, destination_fd: int, destination: str) -> None:
        if sys.platform.startswith("linux"):
            libc = ctypes.CDLL(None, use_errno=True)
            renameat2 = getattr(libc, "renameat2", None)
            if renameat2 is None:
                raise WorkspaceOperationUnsupported("atomic no-replace rename is unavailable")
            renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            renameat2.restype = ctypes.c_int
            result = renameat2(
                source_fd,
                os.fsencode(source),
                destination_fd,
                os.fsencode(destination),
                _RENAME_NOREPLACE,
            )
            if result == 0:
                return
            error_number = ctypes.get_errno()
            if error_number == errno.EEXIST:
                raise WorkspaceDestinationExists("workspace destination already exists")
            if error_number == errno.EXDEV:
                raise WorkspaceOperationUnsupported("cross-device move is not supported")
            if error_number in {errno.ENOSYS, errno.EINVAL}:
                raise WorkspaceOperationUnsupported("atomic no-replace rename is unavailable")
            raise OSError(error_number, os.strerror(error_number))

        try:
            os.stat(destination, dir_fd=destination_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise WorkspaceDestinationExists("workspace destination already exists")
        try:
            os.rename(source, destination, src_dir_fd=source_fd, dst_dir_fd=destination_fd)
        except OSError as error:
            if error.errno == errno.EXDEV:
                raise WorkspaceOperationUnsupported("cross-device move is not supported") from error
            raise

    @staticmethod
    def _sync_directory(directory_fd: int) -> None:
        try:
            os.fsync(directory_fd)
        except OSError as error:
            if sys.platform == "darwin" and error.errno in {errno.EINVAL, errno.ENOTSUP}:
                return
            raise

from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspaceEntryKind,
    WorkspacePath,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceInvalidMove,
    WorkspaceInvalidPath,
    WorkspaceNotAFile,
    WorkspaceOperationTooLarge,
    WorkspaceOperationUnsupported,
    WorkspaceRevisionConflict,
    WorkspaceRootOperationForbidden,
)
from core.agent_sdk.node.workspace.secure_posix_store import SecurePosixWorkspaceStore


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    root.mkdir()
    return root


@pytest.fixture
def store(workspace_root: Path):
    with SecurePosixWorkspaceStore(root=workspace_root) as workspace_store:
        yield workspace_store


@pytest.mark.parametrize(
    "raw",
    ["/etc/passwd", "../secret", "a/../secret", "a/./b", "a//b", "a\\b", "bad\x00name"],
)
def test_workspace_path_rejects_unsafe_input(raw: str) -> None:
    with pytest.raises(WorkspaceInvalidPath):
        WorkspacePath.parse(raw)


def test_workspace_path_allows_root_only_when_requested() -> None:
    assert WorkspacePath.parse("", allow_root=True).value == ""
    with pytest.raises(WorkspaceRootOperationForbidden):
        WorkspacePath.parse("")


def test_file_and_directory_crud(store: SecurePosixWorkspaceStore) -> None:
    directory = WorkspacePath.parse("src")
    file_path = WorkspacePath.parse("src/main.py")

    created_dir = store.create_directory(CreateDirectoryCommand(path=directory))
    assert created_dir.kind is WorkspaceEntryKind.DIRECTORY

    created_file = store.write_file(WriteFileCommand(path=file_path, content=b"print('hello')\n", create_only=True))
    assert created_file.kind is WorkspaceEntryKind.FILE
    assert created_file.size == 15

    page = store.list_dir(WorkspacePath.root())
    assert [(entry.name, entry.kind) for entry in page.entries] == [("src", WorkspaceEntryKind.DIRECTORY)]

    file = store.read_file(file_path, max_bytes=1024)
    assert file.content == b"print('hello')\n"
    assert file.truncated is False
    assert file.entry.revision == created_file.revision

    store.delete_file(file_path)
    store.delete_directory(DeleteDirectoryCommand(path=directory))
    assert store.list_dir(WorkspacePath.root()).entries == ()


def test_new_files_and_directories_are_handed_to_container_uid(workspace_root: Path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: calls.append((fd, uid, gid)))

    with SecurePosixWorkspaceStore(root=workspace_root, container_uid=1001) as owned_store:
        owned_store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src")))
        owned_store.write_file(
            WriteFileCommand(path=WorkspacePath.parse("src/main.py"), content=b"print('hello')\n", create_only=True)
        )

    assert len(calls) == 2
    assert all((uid, gid) == (1001, 1001) for _, uid, gid in calls)
    assert (workspace_root / "src/main.py").read_bytes() == b"print('hello')\n"


def test_file_ownership_failure_removes_temporary_file(workspace_root: Path, monkeypatch) -> None:
    def fail_chown(*_args):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "fchown", fail_chown)
    with SecurePosixWorkspaceStore(root=workspace_root, container_uid=1001) as owned_store:
        with pytest.raises(PermissionError):
            owned_store.write_file(WriteFileCommand(path=WorkspacePath.parse("new.txt"), content=b"new"))

    assert list(workspace_root.iterdir()) == []


def test_list_directories_first_with_stable_names(store: SecurePosixWorkspaceStore) -> None:
    store.write_file(WriteFileCommand(path=WorkspacePath.parse("b.txt"), content=b"b"))
    store.write_file(WriteFileCommand(path=WorkspacePath.parse("A.txt"), content=b"a"))
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("z-dir")))
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("a-dir")))

    entries = store.list_dir(WorkspacePath.root()).entries
    assert [entry.name for entry in entries] == ["a-dir", "z-dir", "A.txt", "b.txt"]


def test_list_directory_is_bounded(store: SecurePosixWorkspaceStore) -> None:
    for name in ("a.txt", "b.txt", "c.txt"):
        store.write_file(WriteFileCommand(path=WorkspacePath.parse(name), content=b"x"))

    first = store.list_dir(WorkspacePath.root(), limit=2)
    second = store.list_dir(WorkspacePath.root(), cursor=first.next_cursor, limit=2)

    assert [entry.name for entry in first.entries] == ["a.txt", "b.txt"]
    assert first.truncated is True
    assert first.next_cursor is not None
    assert [entry.name for entry in second.entries] == ["c.txt"]
    assert second.truncated is False


def test_list_pagination_preserves_global_directory_and_case_order(store: SecurePosixWorkspaceStore) -> None:
    for name in ("b.txt", "C.txt", "d.txt"):
        store.write_file(WriteFileCommand(path=WorkspacePath.parse(name), content=b"x"))
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("z-dir")))

    first = store.list_dir(WorkspacePath.root(), limit=2)
    second = store.list_dir(WorkspacePath.root(), cursor=first.next_cursor, limit=2)

    assert [entry.name for entry in first.entries] == ["z-dir", "b.txt"]
    assert [entry.name for entry in second.entries] == ["C.txt", "d.txt"]


def test_list_directory_rejects_excessive_scan(workspace_root: Path) -> None:
    for name in ("a", "b", "c"):
        (workspace_root / name).touch()
    with SecurePosixWorkspaceStore(root=workspace_root, max_scan_entries=2) as bounded_store:
        with pytest.raises(WorkspaceOperationTooLarge):
            bounded_store.list_dir(WorkspacePath.root())


def test_read_rejects_directory(store: SecurePosixWorkspaceStore) -> None:
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src")))
    with pytest.raises(WorkspaceNotAFile):
        store.read_file(WorkspacePath.parse("src"), max_bytes=1024)


def test_read_reports_truncation(store: SecurePosixWorkspaceStore) -> None:
    path = WorkspacePath.parse("large.txt")
    store.write_file(WriteFileCommand(path=path, content=b"abcdef"))

    result = store.read_file(path, max_bytes=3)

    assert result.content == b"abc"
    assert result.truncated is True
    assert result.entry.size == 6


def test_create_only_does_not_replace_existing_file(store: SecurePosixWorkspaceStore) -> None:
    path = WorkspacePath.parse("note.txt")
    store.write_file(WriteFileCommand(path=path, content=b"old"))

    with pytest.raises(WorkspaceDestinationExists):
        store.write_file(WriteFileCommand(path=path, content=b"new", create_only=True))

    assert store.read_file(path, max_bytes=10).content == b"old"


def test_create_only_commit_detects_destination_created_during_write(
    store: SecurePosixWorkspaceStore, workspace_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = WorkspacePath.parse("note.txt")
    original = store._rename_no_replace

    def race(source_fd: int, source: str, destination_fd: int, destination: str) -> None:
        (workspace_root / destination).write_bytes(b"other")
        original(source_fd, source, destination_fd, destination)

    monkeypatch.setattr(store, "_rename_no_replace", race)
    with pytest.raises(WorkspaceDestinationExists):
        store.write_file(WriteFileCommand(path=path, content=b"new", create_only=True))

    assert (workspace_root / "note.txt").read_bytes() == b"other"
    assert not any(entry.name.startswith(".workspace-tmp-") for entry in workspace_root.iterdir())


def test_write_requires_matching_expected_revision(store: SecurePosixWorkspaceStore) -> None:
    path = WorkspacePath.parse("note.txt")
    created = store.write_file(WriteFileCommand(path=path, content=b"old"))

    updated = store.write_file(WriteFileCommand(path=path, content=b"new", expected_revision=created.revision))

    assert updated.revision != created.revision
    assert store.read_file(path, max_bytes=10).content == b"new"


@pytest.mark.parametrize("existing", [True, False])
def test_write_rejects_stale_or_missing_expected_revision(store: SecurePosixWorkspaceStore, existing: bool) -> None:
    path = WorkspacePath.parse("note.txt")
    if existing:
        store.write_file(WriteFileCommand(path=path, content=b"old"))

    with pytest.raises(WorkspaceRevisionConflict):
        store.write_file(WriteFileCommand(path=path, content=b"new", expected_revision="stale"))

    if existing:
        assert store.read_file(path, max_bytes=10).content == b"old"
    else:
        with pytest.raises(WorkspaceEntryNotFound):
            store.stat(path)


@pytest.mark.parametrize(
    "operation",
    [
        lambda store: store.create_directory(
            CreateDirectoryCommand(path=WorkspacePath.parse("parent/child"), parents=True)
        ),
        lambda store: store.rename(
            RenameCommand(source=WorkspacePath.parse("source.txt"), new_name="target.txt", overwrite=True)
        ),
        lambda store: store.move(
            MoveCommand(
                source=WorkspacePath.parse("source.txt"),
                destination=WorkspacePath.parse("target.txt"),
                overwrite=True,
            )
        ),
    ],
)
def test_unsupported_optional_mutation_modes_are_rejected(store: SecurePosixWorkspaceStore, operation) -> None:
    with pytest.raises(WorkspaceOperationUnsupported):
        operation(store)


def test_optional_mutation_modes_default_to_false() -> None:
    assert CreateDirectoryCommand(path=WorkspacePath.parse("dir")).parents is False
    assert RenameCommand(source=WorkspacePath.parse("a"), new_name="b").overwrite is False
    assert MoveCommand(source=WorkspacePath.parse("a"), destination=WorkspacePath.parse("b")).overwrite is False


def test_atomic_write_failure_preserves_existing_file(
    store: SecurePosixWorkspaceStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = WorkspacePath.parse("note.txt")
    store.write_file(WriteFileCommand(path=path, content=b"old"))

    def fail_replace(*args, **kwargs):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        store.write_file(WriteFileCommand(path=path, content=b"new"))

    assert store.read_file(path, max_bytes=10).content == b"old"
    assert not any(entry.name.startswith(".workspace-tmp-") for entry in store.root.iterdir())


def test_delete_non_empty_directory_requires_recursive(store: SecurePosixWorkspaceStore) -> None:
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src")))
    store.write_file(WriteFileCommand(path=WorkspacePath.parse("src/main.py"), content=b"x"))

    with pytest.raises(WorkspaceDirectoryNotEmpty):
        store.delete_directory(DeleteDirectoryCommand(path=WorkspacePath.parse("src")))

    store.delete_directory(DeleteDirectoryCommand(path=WorkspacePath.parse("src"), recursive=True))
    with pytest.raises(WorkspaceEntryNotFound):
        store.stat(WorkspacePath.parse("src"))


def test_recursive_delete_unlinks_symlink_without_following(
    store: SecurePosixWorkspaceStore, workspace_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    protected = outside / "protected.txt"
    protected.write_text("keep")
    tree = workspace_root / "tree"
    tree.mkdir()
    os.symlink(outside, tree / "outside-link")

    store.delete_directory(DeleteDirectoryCommand(path=WorkspacePath.parse("tree"), recursive=True))

    assert protected.read_text() == "keep"
    assert not tree.exists()


def test_read_rejects_symlink_target(store: SecurePosixWorkspaceStore, workspace_root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    os.symlink(outside, workspace_root / "link")

    with pytest.raises(WorkspaceNotAFile):
        store.read_file(WorkspacePath.parse("link"), max_bytes=1024)


def test_delete_file_removes_symlink_itself(
    store: SecurePosixWorkspaceStore, workspace_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    link = workspace_root / "link"
    os.symlink(outside, link)

    store.delete_file(WorkspacePath.parse("link"))

    assert outside.read_text() == "keep"
    assert not link.is_symlink()


def test_rename_and_move_without_overwrite(store: SecurePosixWorkspaceStore) -> None:
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src")))
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("dst")))
    store.write_file(WriteFileCommand(path=WorkspacePath.parse("src/a.txt"), content=b"a"))

    renamed = store.rename(RenameCommand(source=WorkspacePath.parse("src/a.txt"), new_name="b.txt"))
    assert renamed.path == "src/b.txt"

    moved = store.move(
        MoveCommand(source=WorkspacePath.parse("src/b.txt"), destination=WorkspacePath.parse("dst/b.txt"))
    )
    assert moved.path == "dst/b.txt"

    store.write_file(WriteFileCommand(path=WorkspacePath.parse("src/existing.txt"), content=b"old"))
    with pytest.raises(WorkspaceDestinationExists):
        store.move(
            MoveCommand(
                source=WorkspacePath.parse("dst/b.txt"),
                destination=WorkspacePath.parse("src/existing.txt"),
            )
        )


@pytest.mark.parametrize("new_name", ["", "../escape", "nested/name", 123, None])
def test_rename_rejects_invalid_basename(store: SecurePosixWorkspaceStore, new_name) -> None:
    store.write_file(WriteFileCommand(path=WorkspacePath.parse("file.txt"), content=b"x"))

    with pytest.raises((WorkspaceInvalidPath, WorkspaceRootOperationForbidden)):
        store.rename(RenameCommand(source=WorkspacePath.parse("file.txt"), new_name=new_name))


def test_move_rejects_directory_descendant(store: SecurePosixWorkspaceStore) -> None:
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src")))
    store.create_directory(CreateDirectoryCommand(path=WorkspacePath.parse("src/child")))

    with pytest.raises(WorkspaceInvalidMove):
        store.move(MoveCommand(source=WorkspacePath.parse("src"), destination=WorkspacePath.parse("src/child/moved")))


def test_root_mutations_are_rejected(store: SecurePosixWorkspaceStore) -> None:
    root = WorkspacePath.root()
    with pytest.raises(WorkspaceRootOperationForbidden):
        store.delete_directory(DeleteDirectoryCommand(path=root, recursive=True))
    with pytest.raises(WorkspaceRootOperationForbidden):
        store.rename(RenameCommand(source=root, new_name="renamed"))
    with pytest.raises(WorkspaceRootOperationForbidden):
        store.move(MoveCommand(source=root, destination=WorkspacePath.parse("moved")))

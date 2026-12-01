from __future__ import annotations

import os
from pathlib import Path

import pytest

from core.agent_sdk.node.workspace.ownership import chown_paths, chown_tree, container_uid_for_host


def test_ownership_handoff_is_linux_only() -> None:
    assert container_uid_for_host(1001, platform="linux") == 1001
    assert container_uid_for_host(1001, platform="darwin") is None
    with pytest.raises(ValueError, match="Runner UID 1001"):
        container_uid_for_host(2000, platform="linux")


def test_chown_tree_uses_directory_fds_and_never_follows_symlinks(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "repository"
    nested = root / "nested"
    nested.mkdir(parents=True)
    (root / "file.txt").write_text("workspace")
    (nested / "file.txt").write_text("nested")
    outside = tmp_path / "outside.txt"
    outside.write_text("must-not-change")
    (root / "escape").symlink_to(outside)
    fchown_calls = []
    chown_calls = []

    def fake_fchown(fd: int, uid: int, gid: int) -> None:
        fchown_calls.append((fd, uid, gid))

    def fake_chown(name, uid: int, gid: int, *, dir_fd: int, follow_symlinks: bool) -> None:
        assert not Path(name).is_absolute()
        chown_calls.append((name, uid, gid, dir_fd, follow_symlinks))

    monkeypatch.setattr(os, "fchown", fake_fchown)
    monkeypatch.setattr(os, "chown", fake_chown)

    chown_tree(root, 1001)

    assert len(fchown_calls) == 2
    assert all((uid, gid) == (1001, 1001) for _, uid, gid in fchown_calls)
    assert {call[0] for call in chown_calls} == {"file.txt", "escape"}
    assert all(call[1:3] == (1001, 1001) for call in chown_calls)
    assert all(call[4] is False for call in chown_calls)
    assert outside.read_text() == "must-not-change"


def test_chown_tree_rejects_a_symlink_root(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "repository"
    root.symlink_to(outside, target_is_directory=True)

    with pytest.raises(OSError):
        chown_tree(root, 1001)


def test_chown_paths_uses_directory_fds_for_each_explicit_path(tmp_path: Path, monkeypatch) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    calls = []

    def fake_fchown(fd: int, uid: int, gid: int) -> None:
        calls.append((fd, uid, gid))

    monkeypatch.setattr(os, "fchown", fake_fchown)

    chown_paths([first, second], 1001)

    assert len(calls) == 2
    assert all((uid, gid) == (1001, 1001) for _, uid, gid in calls)


@pytest.mark.parametrize("operation", [chown_tree, lambda path, uid: chown_paths([path], uid)])
def test_ownership_handoff_rejects_an_intermediate_symlink(tmp_path: Path, monkeypatch, operation) -> None:
    outside = tmp_path / "outside"
    target = outside / "group"
    target.mkdir(parents=True)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "nested").symlink_to(outside, target_is_directory=True)
    fchown_calls = []
    monkeypatch.setattr(os, "fchown", lambda *args: fchown_calls.append(args))

    with pytest.raises(OSError):
        operation(workspace / "nested/group", 1001)

    assert fchown_calls == []


def test_chown_tree_skips_entries_removed_during_traversal(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "repository"
    root.mkdir()
    (root / "gone.txt").write_text("temporary")
    original_stat = os.stat

    def removed_stat(name, *args, **kwargs):
        if name == "gone.txt" and kwargs.get("dir_fd") is not None:
            raise FileNotFoundError(name)
        return original_stat(name, *args, **kwargs)

    monkeypatch.setattr(os, "stat", removed_stat)
    monkeypatch.setattr(os, "fchown", lambda *_args: None)
    monkeypatch.setattr(os, "chown", lambda *_args, **_kwargs: None)

    chown_tree(root, 1001)

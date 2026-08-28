"""Tests for LocalFileStore (Task 8): path containment, upload naming, maintenance mode.

Uses a real temp directory as the App data root so realpath resolution, symlink
escape, and traversal rejection are exercised for real — no mocks of the file
system. This is the security-critical surface (the Node Agent reads/writes host
files for an App), so containment is asserted directly.
"""

from __future__ import annotations

import os

import pytest

from core.agent_sdk.exceptions import PathOutsideApp
from core.agent_sdk.node.local_file_store import LocalFileStore


@pytest.fixture
def app_dir(tmp_path):
    root = tmp_path / "agent-apps" / "app-1"
    (root / "workspace").mkdir(parents=True)
    (root / "claude").mkdir(parents=True)
    return root


@pytest.fixture
def store(app_dir):
    return LocalFileStore(app_id="app-1", data_path=str(app_dir))


# --- path containment (plan Step 1) ------------------------------------------


def test_reject_path_traversal(store) -> None:
    with pytest.raises(PathOutsideApp):
        store.resolve("../other-app/secret")
    with pytest.raises(PathOutsideApp):
        store.resolve("workspace/../../escape")


def test_reject_absolute_path(store) -> None:
    with pytest.raises(PathOutsideApp):
        store.resolve("/etc/passwd")


def test_reject_symlink_escape(store, app_dir) -> None:
    link = app_dir / "workspace" / "link"
    os.symlink("/etc/passwd", link)
    with pytest.raises(PathOutsideApp):
        store.read("workspace/link")


def test_resolve_allows_paths_inside_app(store, app_dir) -> None:
    resolved = store.resolve("workspace/report.txt")
    assert str(resolved).startswith(str(app_dir))


# --- read / write / list / delete --------------------------------------------


def test_write_then_read_roundtrip(store) -> None:
    store.write("workspace/note.txt", b"hello")
    assert store.read("workspace/note.txt") == b"hello"


def test_list_returns_relative_entries(store) -> None:
    store.write("workspace/a.txt", b"a")
    store.write("workspace/sub/b.txt", b"b")
    listed = set(store.list("workspace"))
    assert "a.txt" in listed
    assert "sub" in listed


def test_delete_removes_file(store) -> None:
    store.write("workspace/x.txt", b"x")
    store.delete("workspace/x.txt")
    with pytest.raises(FileNotFoundError):
        store.read("workspace/x.txt")


# --- upload versioning (plan Step 1) -----------------------------------------


def test_upload_versioning(store) -> None:
    assert store.enforce_upload_naming("report.pdf") == "workspace/uploads/report.pdf"
    store.touch("workspace/uploads/report.pdf")
    assert store.enforce_upload_naming("report.pdf") == "workspace/uploads/report-v1.pdf"
    store.touch("workspace/uploads/report-v1.pdf")
    assert store.enforce_upload_naming("report.pdf") == "workspace/uploads/report-v2.pdf"


def test_upload_sanitizes_unsafe_filename(store) -> None:
    # a filename carrying path separators is reduced to its basename
    assert store.enforce_upload_naming("../../etc/passwd") == "workspace/uploads/passwd"
    assert store.enforce_upload_naming("a/b/c.txt") == "workspace/uploads/c.txt"


def test_written_upload_has_0755_permissions(store, app_dir) -> None:
    name = store.enforce_upload_naming("report.pdf")
    store.write(name, b"data", mode=0o755)
    mode = (app_dir / "workspace" / "uploads" / "report.pdf").stat().st_mode & 0o777
    assert mode == 0o755


# --- maintenance mode: only list/read/delete allowed -------------------------


def test_maintenance_mode_blocks_write_but_allows_read_delete(app_dir) -> None:
    store = LocalFileStore(app_id="app-1", data_path=str(app_dir), maintenance=True)
    store_rw = LocalFileStore(app_id="app-1", data_path=str(app_dir))
    store_rw.write("workspace/keep.txt", b"k")

    # read + list + delete still work in maintenance mode
    assert store.read("workspace/keep.txt") == b"k"
    assert "keep.txt" in store.list("workspace")

    with pytest.raises(PermissionError):
        store.write("workspace/new.txt", b"n")

    store.delete("workspace/keep.txt")
    with pytest.raises(FileNotFoundError):
        store.read("workspace/keep.txt")


# --- init_app_dirs -----------------------------------------------------------


def test_init_app_dirs_creates_workspace_and_claude(tmp_path) -> None:
    root = tmp_path / "agent-apps" / "app-2"
    store = LocalFileStore(app_id="app-2", data_path=str(root))
    store.init_app_dirs()
    assert (root / "workspace").is_dir()
    assert (root / "claude").is_dir()
    assert (root / "workspace" / "uploads").is_dir()

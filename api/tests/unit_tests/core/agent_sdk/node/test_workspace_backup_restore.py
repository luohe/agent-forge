"""restore_snapshot: JSONL tail repair, atomic swap, rollback, key validation."""

from __future__ import annotations

import os
import tarfile
from pathlib import Path

import pytest
import zstandard as zstd

from core.agent_sdk.node.workspace_backup.oss import SnapshotNotFoundError
from core.agent_sdk.node.workspace_backup.restore import (
    InvalidSnapshotKeyError,
    RestoreIOError,
    repair_jsonl_tail,
    restore_snapshot,
    validate_snapshot_key,
)

from .workspace_backup_testkit import FakeSnapshotOSS, make_archive, write_app_tree

_NODE = "node-1"
_APP = "app-1"
_ROLE = "preview"


def _key() -> str:
    return f"agent-workspace-backup/{_NODE}/{_APP}/{_ROLE}/20261115-083000.tar.zst"


def _app_root(tmp_path: Path) -> Path:
    root = tmp_path / _ROLE / _APP
    root.mkdir(parents=True)
    return root


# --- repair_jsonl_tail -------------------------------------------------------


def test_repair_intact_file_is_untouched(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"one":1}\r\n{"two":2}\n')
    assert repair_jsonl_tail(path) is False
    assert path.read_bytes() == b'{"one":1}\r\n{"two":2}\n'


def test_repair_truncates_partial_tail_line(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"one":1}\n{"two":2}\n{"three":')
    assert repair_jsonl_tail(path) is True
    assert path.read_bytes() == b'{"one":1}\n{"two":2}\n'


def test_repair_valid_last_line_without_newline_is_kept(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"one":1}\n{"two":2}')
    assert repair_jsonl_tail(path) is False
    assert path.read_bytes() == b'{"one":1}\n{"two":2}'


def test_repair_drops_multiple_invalid_tail_lines(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b'{"one":1}\nnot-json\n{"broken":')
    assert repair_jsonl_tail(path) is True
    assert path.read_bytes() == b'{"one":1}\n'


def test_repair_fully_invalid_file_becomes_empty(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b"garbage\nstill garbage\n")
    assert repair_jsonl_tail(path) is True
    assert path.read_bytes() == b""


def test_repair_empty_file_is_untouched(tmp_path) -> None:
    path = tmp_path / "a.jsonl"
    path.write_bytes(b"")
    assert repair_jsonl_tail(path) is False


# --- validate_snapshot_key ----------------------------------------------------


def test_validate_accepts_own_prefix() -> None:
    validate_snapshot_key(node_id=_NODE, app_id=_APP, role=_ROLE, snapshot_key=_key())


@pytest.mark.parametrize(
    "snapshot_key",
    [
        "agent-workspace-backup/other-node/app-1/preview/20261115-083000.tar.zst",
        "agent-workspace-backup/node-1/other-app/preview/20261115-083000.tar.zst",
        "agent-workspace-backup/node-1/app-1/published/20261115-083000.tar.zst",
        "agent-workspace-backup/node-1/app-1/preview/20261115-083000.tar.gz",
        "agent-workspace-backup/node-1/app-1/preview/nested/20261115-083000.tar.zst",
        "agent-workspace-backup/node-1/app-1/preview/not-a-timestamp.tar.zst",
        "agent-workspace-backup/node-1/app-1/preview/",
        "",
    ],
)
def test_validate_rejects_foreign_or_malformed_keys(snapshot_key) -> None:
    with pytest.raises(InvalidSnapshotKeyError):
        validate_snapshot_key(node_id=_NODE, app_id=_APP, role=_ROLE, snapshot_key=snapshot_key)


# --- restore_snapshot ----------------------------------------------------------


def test_restore_replaces_dirs_and_repairs_jsonl(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(
        root,
        {
            "claude/projects/old/deleted.jsonl": b'{"old":true}\n',
            "workspace/stale.py": b"old",
            "attachments/keep.dat": b"binary-must-survive",
        },
    )
    archive = make_archive(
        {
            "claude/projects/p/s1.jsonl": b'{"ok":1}\n{"ok":2}\n{"partial',
            "claude/settings.json": b"{}",
            "workspace/src/app.py": b"print('new')",
        }
    )
    oss = FakeSnapshotOSS({_key(): archive})

    repaired = restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)

    assert repaired == ["claude/projects/p/s1.jsonl"]
    assert (root / "claude/projects/p/s1.jsonl").read_bytes() == b'{"ok":1}\n{"ok":2}\n'
    assert (root / "claude/settings.json").read_bytes() == b"{}"
    assert (root / "workspace/src/app.py").read_bytes() == b"print('new')"
    assert not (root / "claude/projects/old/deleted.jsonl").exists()
    assert not (root / "workspace/stale.py").exists()
    assert (root / "attachments/keep.dat").read_bytes() == b"binary-must-survive"
    # staging and parked copies are gone
    assert [p.name for p in root.parent.iterdir()] == [_APP]
    assert not any(name.startswith(".restore-old-") for name in os.listdir(root))


def test_restore_replaces_into_missing_dirs(tmp_path) -> None:
    root = _app_root(tmp_path)
    archive = make_archive({"claude/s.jsonl": b'{"x":1}\n', "workspace/w.txt": b"data"})
    oss = FakeSnapshotOSS({_key(): archive})
    repaired = restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)
    assert repaired == []
    assert (root / "claude/s.jsonl").exists()
    assert (root / "workspace/w.txt").exists()


def test_restore_rejects_invalid_key_without_touching_files(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/keep.txt": b"keep"})
    oss = FakeSnapshotOSS({})
    with pytest.raises(InvalidSnapshotKeyError):
        restore_snapshot(
            snapshot_key="agent-workspace-backup/other-node/app-1/preview/20261115-083000.tar.zst",
            node_id=_NODE,
            app_id=_APP,
            role=_ROLE,
            app_root=root,
            oss=oss,
        )
    assert (root / "workspace/keep.txt").exists()


def test_restore_missing_object_raises_not_found(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/keep.txt": b"keep"})
    oss = FakeSnapshotOSS({})
    with pytest.raises(SnapshotNotFoundError):
        restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)
    assert (root / "workspace/keep.txt").exists()


def test_restore_corrupt_archive_raises_io_error_and_keeps_files(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/keep.txt": b"keep"})
    oss = FakeSnapshotOSS({_key(): b"not-a-real-archive"})
    with pytest.raises(RestoreIOError):
        restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)
    assert (root / "workspace/keep.txt").exists()


def test_restore_rolls_back_when_second_swap_fails(tmp_path, monkeypatch) -> None:
    root = _app_root(tmp_path)
    write_app_tree(
        root,
        {"claude/old.jsonl": b'{"old":1}\n', "workspace/old.txt": b"old-content"},
    )
    archive = make_archive({"claude/new.jsonl": b'{"new":1}\n', "workspace/new.txt": b"new-content"})
    oss = FakeSnapshotOSS({_key(): archive})

    real_rename = os.rename
    state = {"failed": False}

    def flaky_rename(src, dst):
        # Fail exactly the workspace swap (claude swaps first, per SNAPSHOT_SUBDIRS order).
        if Path(dst).name == "workspace" and not state["failed"]:
            state["failed"] = True
            raise OSError("fs error during swap")
        return real_rename(src, dst)

    import core.agent_sdk.node.workspace_backup.restore as restore_mod

    monkeypatch.setattr(restore_mod.os, "rename", flaky_rename)

    with pytest.raises(RestoreIOError):
        restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)

    assert state["failed"] is True
    assert (root / "claude/old.jsonl").read_bytes() == b'{"old":1}\n'
    assert not (root / "claude/new.jsonl").exists()
    assert (root / "workspace/old.txt").read_bytes() == b"old-content"
    assert not (root / "workspace/new.txt").exists()
    assert not any(name.startswith(".restore-old-") for name in os.listdir(root))


def test_restore_rejects_traversal_members(tmp_path) -> None:
    root = _app_root(tmp_path)
    archive = make_archive({"workspace/../evil.txt": b"escape"})
    oss = FakeSnapshotOSS({_key(): archive})
    with pytest.raises(RestoreIOError):
        restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)
    assert not (tmp_path / _ROLE / "evil.txt").exists()
    assert [p.name for p in root.parent.iterdir()] == [_APP]


def _archive_with_absolute() -> bytes:
    import io

    raw = io.BytesIO()
    compressor = zstd.ZstdCompressor()
    with compressor.stream_writer(raw, closefd=False) as zstream:
        with tarfile.open(fileobj=zstream, mode="w|") as tar:
            info = tarfile.TarInfo("/tmp/abs-evil")
            info.size = 4
            tar.addfile(info, io.BytesIO(b"evil"))
    return raw.getvalue()


def test_restore_absolute_members_are_relativized_inside_discarded_staging(tmp_path) -> None:
    """CPython's data filter rewrites absolute names to dest-relative ones, so a
    hostile absolute member lands in the staging dir (cleaned up) and never
    escapes to the host; restore itself succeeds with an empty effective tree."""
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/keep.txt": b"keep"})
    oss = FakeSnapshotOSS({_key(): _archive_with_absolute()})
    repaired = restore_snapshot(snapshot_key=_key(), node_id=_NODE, app_id=_APP, role=_ROLE, app_root=root, oss=oss)
    assert repaired == []
    assert not Path("/tmp/abs-evil").exists()
    # archive lacks workspace/ -> live workspace is removed (point-in-time restore)
    assert not (root / "workspace").exists()
    assert [p.name for p in root.parent.iterdir()] == [_APP]

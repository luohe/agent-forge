"""pack_snapshot archive shape + retention_cleanup policy (Fake OSS, no network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from core.agent_sdk.node.workspace_backup.snapshot import (
    BackupIOError,
    BackupTooLargeError,
    pack_snapshot,
    retention_cleanup,
    snapshot_key,
    snapshot_prefix,
)

from .workspace_backup_testkit import FakeSnapshotOSS, make_archive, read_archive, write_app_tree


def _app_root(tmp_path, role="preview", app_id="app-1"):
    root = tmp_path / role / app_id
    root.mkdir(parents=True)
    return root


def test_pack_snapshot_top_level_is_exactly_claude_and_workspace(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(
        root,
        {
            "claude/projects/p/session-1.jsonl": b'{"type":"x"}\n',
            "claude/settings.json": b"{}",
            "workspace/src/app.py": b"print('hi')",
            "workspace/uploads/logo.png": b"\x89PNG",
            "attachments/bin.dat": b"must-not-be-packed",
            "runtime/pidfile": b"must-not-be-packed",
        },
    )
    oss = FakeSnapshotOSS()
    moment = datetime(2026, 11, 15, 8, 30, 0, tzinfo=UTC)
    result = pack_snapshot(app_root=root, app_id="app-1", role="preview", node_id="node-1", oss=oss, now=moment)

    assert result.snapshot_key == "agent-workspace-backup/node-1/app-1/preview/20261115-083000.tar.zst"
    assert result.time == "2026-11-15T08:30:00Z"

    blob = oss.store[result.snapshot_key]
    assert result.size_bytes == len(blob)
    entries = read_archive(blob)
    top_level = {name.rstrip("/") for name in entries if "/" not in name.rstrip("/")}
    assert top_level == {"claude", "workspace"}
    assert entries["claude/projects/p/session-1.jsonl"] == b'{"type":"x"}\n'
    assert entries["workspace/src/app.py"] == b"print('hi')"
    assert not any(name.startswith(("attachments", "runtime")) for name in entries)


def test_pack_snapshot_rejects_workspace_over_max_bytes(tmp_path) -> None:
    """Q5: workspace 超过容量闸在打包前就报 backup_too_large,oss 无任何写入。"""
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/big.bin": b"x" * 100, "claude/s.jsonl": b'{"x":1}\n'})
    oss = FakeSnapshotOSS()
    with pytest.raises(BackupTooLargeError) as exc:
        pack_snapshot(
            app_root=root, app_id="app-1", role="preview", node_id="node-1", oss=oss, max_bytes=64
        )
    assert "exceeds" in str(exc.value)
    assert oss.store == {}  # 无任何对象被上传


def test_pack_snapshot_uncapped_when_max_bytes_zero(tmp_path) -> None:
    root = _app_root(tmp_path)
    write_app_tree(root, {"workspace/a.txt": b"x"})
    oss = FakeSnapshotOSS()
    # 边界: max_bytes=0(关闭闸) 也应照常打
    result = pack_snapshot(
        app_root=root, app_id="app-1", role="preview", node_id="node-1", oss=oss, max_bytes=0
    )
    assert result.snapshot_key in oss.store
    top_level = {
        name.rstrip("/") for name in read_archive(oss.store[result.snapshot_key]) if "/" not in name.rstrip("/")
    }
    assert top_level == {"workspace"}


def test_pack_snapshot_without_data_raises_backup_io_error(tmp_path) -> None:
    root = _app_root(tmp_path)
    oss = FakeSnapshotOSS()
    with pytest.raises(BackupIOError):
        pack_snapshot(app_root=root, app_id="app-1", role="preview", node_id="node-1", oss=oss)
    assert oss.store == {}
    assert list(root.parent.iterdir()) == [root]  # temp archive cleaned up / never created


def test_key_and_prefix_format() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert snapshot_key("n", "a", "published", moment) == "agent-workspace-backup/n/a/published/20260102-030405.tar.zst"
    assert snapshot_prefix("n", "a", "preview") == "agent-workspace-backup/n/a/preview/"


def _key_for(ts: str, prefix: str = "agent-workspace-backup/n1/a1/preview/") -> str:
    return f"{prefix}{ts}.tar.zst"


def test_retention_keeps_newest_n_and_deletes_aged() -> None:
    now = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)
    keys = {
        _key_for("20261115-113300"): make_archive({"workspace/a": b"4"}),  # newest
        _key_for("20261115-113200"): make_archive({"workspace/a": b"3"}),  # second newest
        _key_for("20261115-113100"): make_archive({"workspace/a": b"2"}),  # over count (index 2)
        _key_for("20261115-113000"): make_archive({"workspace/a": b"1"}),  # over count (index 3)
        _key_for("20261101-000000"): make_archive({"workspace/a": b"5"}),  # older than 7 days
    }
    oss = FakeSnapshotOSS(keys)
    deleted = retention_cleanup(
        node_id="n1", app_id="a1", role="preview", oss=oss, retain_count=2, retention_days=7, now=now
    )
    assert set(deleted) == {_key_for("20261115-113100"), _key_for("20261115-113000"), _key_for("20261101-000000")}
    assert set(oss.store) == {_key_for("20261115-113300"), _key_for("20261115-113200")}


def test_retention_delete_failure_does_not_abort_sweep() -> None:
    now = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)
    keys = {
        _key_for("20261115-113000"): b"x",
        _key_for("20261114-000000"): b"x",
        _key_for("20261110-000000"): b"x",
    }
    oss = FakeSnapshotOSS(keys)
    failing = _key_for("20261114-000000")
    original_delete = oss.delete_object

    def flaky_delete(key):
        if key == failing:
            raise RuntimeError("oss down")
        original_delete(key)

    oss.delete_object = flaky_delete
    deleted = retention_cleanup(
        node_id="n1", app_id="a1", role="preview", oss=oss, retain_count=1, retention_days=7, now=now
    )
    assert deleted == [_key_for("20261110-000000")]
    assert failing in oss.store


def test_retention_scopes_to_exact_prefix() -> None:
    now = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)
    own_old = _key_for("20261101-000000")
    other_role = "agent-workspace-backup/n1/a1/published/20261101-000000.tar.zst"
    other_app = "agent-workspace-backup/n1/a2/preview/20261101-000000.tar.zst"
    oss = FakeSnapshotOSS({own_old: b"x", other_role: b"x", other_app: b"x"})
    retention_cleanup(node_id="n1", app_id="a1", role="preview", oss=oss, retain_count=5, retention_days=7, now=now)
    assert oss.deleted == [own_old]
    assert other_role in oss.store
    assert other_app in oss.store


def test_retention_age_uses_last_modified_when_name_unparsable() -> None:
    now = datetime(2026, 11, 15, 12, 0, 0, tzinfo=UTC)
    weird = "agent-workspace-backup/n1/a1/preview/manual-copy.tar.zst"
    oss = FakeSnapshotOSS({weird: b"x"})
    oss.last_modified[weird] = now - timedelta(days=30)
    deleted = retention_cleanup(
        node_id="n1", app_id="a1", role="preview", oss=oss, retain_count=10, retention_days=7, now=now
    )
    assert deleted == [weird]

"""SnapshotOSS key conversion + boto3 call shape (mocked client, no network)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from core.agent_sdk.node.workspace_backup.oss import SnapshotNotFoundError, SnapshotOSS, build_snapshot_oss


class _FakeStorage:
    def __init__(self, folder: str | None) -> None:
        self.bucket_name = "agent-forge"
        self.folder = folder
        self.client = MagicMock()


def test_physical_key_prefixes_folder() -> None:
    oss = SnapshotOSS(_FakeStorage("base/path"))
    assert oss.physical_key("agent-workspace-backup/n1/a1/preview/20261115-010203.tar.zst") == (
        "base/path/agent-workspace-backup/n1/a1/preview/20261115-010203.tar.zst"
    )


def test_physical_key_without_folder_is_identity() -> None:
    oss = SnapshotOSS(_FakeStorage(None))
    logical = "agent-workspace-backup/n1/a1/preview/20261115-010203.tar.zst"
    assert oss.physical_key(logical) == logical
    assert oss.logical_key(logical) == logical


def test_logical_key_strips_folder_only_at_prefix() -> None:
    oss = SnapshotOSS(_FakeStorage("base/"))
    physical = "base/agent-workspace-backup/n1/a1/published/20261115-010203.tar.zst"
    assert oss.logical_key(physical) == "agent-workspace-backup/n1/a1/published/20261115-010203.tar.zst"
    other = "other/agent-workspace-backup/x.tar.zst"
    assert oss.logical_key(other) == other


def test_put_snapshot_uploads_fileobj_with_prefixed_key(tmp_path) -> None:
    storage = _FakeStorage("base")
    captured: dict[str, object] = {}

    def fake_upload(stream, bucket, key, **_kwargs):
        captured["bytes"] = stream.read()
        captured["bucket"] = bucket
        captured["key"] = key

    storage.client.upload_fileobj.side_effect = fake_upload
    oss = SnapshotOSS(storage)
    payload = tmp_path / "snap.tar.zst"
    payload.write_bytes(b"fake-archive")
    oss.put_snapshot("agent-workspace-backup/n1/a1/preview/t.tar.zst", payload)
    assert captured == {
        "bytes": b"fake-archive",
        "bucket": "agent-forge",
        "key": "base/agent-workspace-backup/n1/a1/preview/t.tar.zst",
    }


def test_download_snapshot_streams_to_file_with_prefixed_key(tmp_path) -> None:
    storage = _FakeStorage("base")

    def fake_download(bucket, key, stream, **_kwargs):
        assert (bucket, key) == ("agent-forge", "base/agent-workspace-backup/n1/a1/preview/t.tar.zst")
        stream.write(b"archive-bytes")

    storage.client.download_fileobj.side_effect = fake_download
    oss = SnapshotOSS(storage)
    target = tmp_path / "out.tar.zst"
    oss.download_snapshot("agent-workspace-backup/n1/a1/preview/t.tar.zst", target)
    assert target.read_bytes() == b"archive-bytes"


def test_download_snapshot_maps_no_such_key_to_not_found(tmp_path) -> None:
    storage = _FakeStorage(None)
    storage.client.download_fileobj.side_effect = ClientError(
        {"Error": {"Code": "NoSuchKey", "Message": "no"}}, "GetObject"
    )
    oss = SnapshotOSS(storage)
    with pytest.raises(SnapshotNotFoundError):
        oss.download_snapshot("agent-workspace-backup/missing.tar.zst", tmp_path / "out")


def test_download_snapshot_reraises_other_client_errors(tmp_path) -> None:
    storage = _FakeStorage(None)
    storage.client.download_fileobj.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "no"}}, "GetObject"
    )
    oss = SnapshotOSS(storage)
    with pytest.raises(ClientError):
        oss.download_snapshot("agent-workspace-backup/x.tar.zst", tmp_path / "out")


def test_list_snapshots_paginates_and_returns_logical_keys() -> None:
    storage = _FakeStorage("base")
    storage.client.list_objects_v2.side_effect = [
        {
            "Contents": [{"Key": "base/agent-workspace-backup/n1/a1/preview/1.tar.zst", "Size": 5}],
            "IsTruncated": True,
            "NextContinuationToken": "tok-1",
        },
        {
            "Contents": [{"Key": "base/agent-workspace-backup/n1/a1/preview/2.tar.zst", "Size": 6}],
            "IsTruncated": False,
        },
    ]
    oss = SnapshotOSS(storage)
    objects = oss.list_snapshots("agent-workspace-backup/n1/a1/preview/")
    assert [obj.logical_key for obj in objects] == [
        "agent-workspace-backup/n1/a1/preview/1.tar.zst",
        "agent-workspace-backup/n1/a1/preview/2.tar.zst",
    ]
    assert [obj.size for obj in objects] == [5, 6]
    calls = storage.client.list_objects_v2.call_args_list
    assert calls[0].kwargs == {"Bucket": "agent-forge", "Prefix": "base/agent-workspace-backup/n1/a1/preview/"}
    assert calls[1].kwargs["ContinuationToken"] == "tok-1"


_PUSHED_OSS = {
    "storage_type": "jdcloud-oss",
    "oss_bucket_name": "agent-forge",
    "oss_access_key": "ak",
    "oss_secret_key": "sk",
    "oss_region": "cn-north-1",
    "oss_endpoint": "https://example.invalid",
}


def test_build_snapshot_oss_prefixes_pushed_path(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.oss.build_s3_client",
        lambda **_kwargs: object(),
    )
    oss = build_snapshot_oss({**_PUSHED_OSS, "oss_path": "dev-e2e-test/"})
    assert oss is not None
    logical = "agent-workspace-backup/n1/a1/preview/20261122-102327.tar.zst"
    assert oss.physical_key(logical) == f"dev-e2e-test/{logical}"


def test_build_snapshot_oss_explicit_empty_path_stays_unprefixed(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.oss.build_s3_client",
        lambda **_kwargs: object(),
    )
    monkeypatch.setattr("configs.dify_config.JDCLOUD_OSS_PATH", "dev-e2e-test", raising=False)
    oss = build_snapshot_oss({**_PUSHED_OSS, "oss_path": None})
    assert oss is not None
    logical = "agent-workspace-backup/n1/a1/preview/t.tar.zst"
    assert oss.physical_key(logical) == logical


def test_build_snapshot_oss_legacy_push_uses_env_path(monkeypatch) -> None:
    monkeypatch.setattr(
        "core.agent_sdk.node.workspace_backup.oss.build_s3_client",
        lambda **_kwargs: object(),
    )
    monkeypatch.setattr("configs.dify_config.JDCLOUD_OSS_PATH", "dev-e2e-test", raising=False)
    oss = build_snapshot_oss(_PUSHED_OSS)
    assert oss is not None
    logical = "agent-workspace-backup/n1/a1/preview/t.tar.zst"
    assert oss.physical_key(logical) == f"dev-e2e-test/{logical}"


def test_delete_object_uses_prefixed_physical_key() -> None:
    storage = _FakeStorage("base")
    oss = SnapshotOSS(storage)
    oss.delete_object("agent-workspace-backup/n1/a1/preview/t.tar.zst")
    storage.client.delete_object.assert_called_once_with(
        Bucket="agent-forge", Key="base/agent-workspace-backup/n1/a1/preview/t.tar.zst"
    )

"""Snapshot object access on a generic S3-compatible object store.

The backup path no longer dispatches by ``STORAGE_TYPE`` — it's backend-agnostic:
any S3-compatible object store (JD Cloud OSS / AWS S3 / Aliyun OSS / Tencent COS
/ MinIO) satisfies the snapshot contract today. Credentials come from
control-plane push (``_resolve_oss_config``), with node env (``JDCLOUD_OSS_*``)
as the fallback. The contract exposes *logical* keys
(``agent-workspace-backup/{node_id}/{app_id}/{role}/{ts}.tar.zst``); the physical
key is that logical key under the configured object path (pushed ``oss_path``,
else ``JDCLOUD_OSS_PATH``; empty when neither is set).
"""

from __future__ import annotations

import logging
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError

from core.agent_sdk.node.workspace_backup.progress import counting_reader, counting_writer
from extensions.storage.s3_compat import build_s3_client

logger = logging.getLogger(__name__)

# The snapshot contract requires an S3-compatible backend (boto3 s3-compatible
# API); all of these satisfy the upload/download/list/delete contract today.
# Local/opendal degrade to backup-unavailable.
_S3_COMPATIBLE_STORAGE_TYPES = frozenset({"jdcloud-oss", "s3", "aliyun-oss", "tencent-cos"})

# Q4: explicit transfer tuning for multi-GB snapshots (boto3 defaults were implicit
# before; we're making the contract visible — 16MiB parts keep part-count low enough
# for tens-of-GB archives under S3's 10000-part limit, 8 threads upload/download).
_UPLOAD_TRANSFER_CONFIG = TransferConfig(
    multipart_threshold=8 * 1024 * 1024,
    multipart_chunksize=16 * 1024 * 1024,
    max_concurrency=8,
)
_DOWNLOAD_TRANSFER_CONFIG = TransferConfig(
    multipart_threshold=8 * 1024 * 1024,
    multipart_chunksize=16 * 1024 * 1024,
    max_concurrency=8,
)


class SnapshotNotFoundError(Exception):
    """The requested snapshot object does not exist in OSS."""


@dataclass(frozen=True)
class SnapshotObject:
    logical_key: str
    last_modified: datetime | None
    size: int


class _StorageLike(Protocol):
    """The subset of JDCloudOSSStorage the snapshot path relies on."""

    bucket_name: str | None
    folder: str | None
    client: Any


class SnapshotOSS:
    """Logical-key <-> physical-key adapter over an existing storage instance."""

    def __init__(self, storage: _StorageLike) -> None:
        self._bucket = storage.bucket_name
        self._folder = (storage.folder or "").strip("/")
        self._client = storage.client

    @property
    def bucket_name(self) -> str | None:
        return self._bucket

    def physical_key(self, logical_key: str) -> str:
        return posixpath.join(self._folder, logical_key) if self._folder else logical_key

    def logical_key(self, physical_key: str) -> str:
        prefix = f"{self._folder}/" if self._folder else ""
        if prefix and physical_key.startswith(prefix):
            return physical_key[len(prefix) :]
        return physical_key

    def put_snapshot(self, logical_key: str, local_path: Path, progress_cb=None) -> None:
        size = local_path.stat().st_size
        with open(local_path, "rb") as stream:
            wrapped = (
                counting_reader(stream, lambda done: progress_cb(done, size)) if progress_cb is not None else stream
            )
            self._client.upload_fileobj(
                wrapped,
                self._bucket,
                self.physical_key(logical_key),
                Config=_UPLOAD_TRANSFER_CONFIG,
            )

    def download_snapshot(self, logical_key: str, local_path: Path, progress_cb=None) -> None:
        try:
            size = self._object_size(logical_key)
            with open(local_path, "wb") as stream:
                wrapped = (
                    counting_writer(stream, lambda done: progress_cb(done, size)) if progress_cb is not None else stream
                )
                self._client.download_fileobj(
                    self._bucket,
                    self.physical_key(logical_key),
                    wrapped,
                    Config=_DOWNLOAD_TRANSFER_CONFIG,
                )
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NoSuchBucket"}:
                raise SnapshotNotFoundError(logical_key) from error
            raise

    def _object_size(self, logical_key: str) -> int:
        """Content-Length of one object; 0 when the head is unreadable (progress only)."""
        try:
            head = self._client.head_object(Bucket=self._bucket, Key=self.physical_key(logical_key))
            return int(head.get("ContentLength") or 0)
        except ClientError:
            return 0

    def list_snapshots(self, logical_prefix: str) -> list[SnapshotObject]:
        """List every object under the logical prefix, following pagination."""

        objects: list[SnapshotObject] = []
        continuation: str | None = None
        while True:
            kwargs: dict[str, object] = {"Bucket": self._bucket, "Prefix": self.physical_key(logical_prefix)}
            if continuation:
                kwargs["ContinuationToken"] = continuation
            response = self._client.list_objects_v2(**kwargs)
            for entry in response.get("Contents", []):
                objects.append(
                    SnapshotObject(
                        logical_key=self.logical_key(entry["Key"]),
                        last_modified=entry.get("LastModified"),
                        size=entry.get("Size", 0),
                    )
                )
            if response.get("IsTruncated"):
                continuation = response.get("NextContinuationToken")
                if not continuation:
                    break
            else:
                break
        return objects

    def delete_object(self, logical_key: str) -> None:
        self._client.delete_object(Bucket=self._bucket, Key=self.physical_key(logical_key))


def _resolve_oss_config(oss_config: Mapping[str, object] | None) -> SimpleNamespace | None:
    """Resolve the unified S3-compat storage config (push-first, node env fallback).

    Push通路(控制面 self-config push)带 ``storage_type``/``oss_*`` 键; 为空则回退
    node 自己的 ``JDCLOUD_OSS_*`` env 值(本地 dev / systemd 形态)。结果: 一组可直接
    喂给 ``build_s3_client`` 的 ``bucket_name`` / ``endpoint`` / ``region`` /
    ``access_key`` / ``secret_key``, 外加与控制面列表同一的 ``folder``
    (``oss_path`` / ``JDCLOUD_OSS_PATH``)。任一关键字段缺失即返回 None。
    """
    if oss_config:
        storage_type = str(oss_config.get("storage_type") or "")
        bucket_name = oss_config.get("oss_bucket_name")
        access_key = oss_config.get("oss_access_key")
        secret_key = oss_config.get("oss_secret_key")
        region = oss_config.get("oss_region")
        endpoint = oss_config.get("oss_endpoint")
        # 旧控制面不下发 oss_path。缺键时用节点 env,显式空值表示无前缀。
        if "oss_path" in oss_config:
            folder = oss_config.get("oss_path")
        else:
            from configs import dify_config

            folder = dify_config.JDCLOUD_OSS_PATH
    else:
        from configs import dify_config

        storage_type = str(dify_config.STORAGE_TYPE)
        bucket_name = dify_config.JDCLOUD_OSS_BUCKET_NAME
        access_key = dify_config.JDCLOUD_OSS_ACCESS_KEY
        secret_key = dify_config.JDCLOUD_OSS_SECRET_KEY
        region = dify_config.JDCLOUD_OSS_REGION
        endpoint = dify_config.JDCLOUD_OSS_ENDPOINT
        folder = dify_config.JDCLOUD_OSS_PATH

    if not (bucket_name and access_key and secret_key and endpoint):
        return None
    if storage_type not in _S3_COMPATIBLE_STORAGE_TYPES:
        return None
    return SimpleNamespace(
        bucket_name=str(bucket_name),
        access_key=str(access_key),
        secret_key=str(secret_key),
        region=str(region) if region else "cn-north-1",
        endpoint=str(endpoint),
        folder=str(folder).strip("/") if isinstance(folder, str) else "",
    )


def oss_credentials_present(oss_config: Mapping[str, object] | None = None) -> bool:
    """The unified S3 config (push-first, env-fallback) is complete and usable."""
    return _resolve_oss_config(oss_config) is not None


def build_snapshot_oss(oss_config: Mapping[str, object] | None = None) -> SnapshotOSS | None:
    """Construct the adapter over a generic S3-compatible backend.

    push 下发凭据(storage_type/oss_*)优先; 否则回落 node 自身 ``JDCLOUD_OSS_*``
    env。后端无关 —— 只要最终凭据指向任意 S3 兼容端点都可用。
    """

    cfg = _resolve_oss_config(oss_config)
    if cfg is None:
        return None
    client = build_s3_client(
        access_key=cfg.access_key,
        secret_key=cfg.secret_key,
        endpoint=cfg.endpoint,
        region=cfg.region,
    )
    return SnapshotOSS(SimpleNamespace(bucket_name=cfg.bucket_name, folder=cfg.folder, client=client))

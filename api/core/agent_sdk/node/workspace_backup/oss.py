"""Snapshot object access on the existing JD Cloud OSS storage (ADR D2).

The backup path does not build a new object store: it reuses the boto3 client
already constructed by :class:`JDCloudOSSStorage` (endpoint resolution,
addressing style, JD Cloud checksum fallback, ``JDCLOUD_OSS_*`` credentials).
The contract exposes *logical* keys
(``agent-workspace-backup/{node_id}/{app_id}/{role}/{ts}.tar.zst``); the
physical key is the logical key prefixed with ``storage.folder``, exactly how
the storage backend wraps filenames itself.
"""

from __future__ import annotations

import logging
import posixpath
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)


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

    def put_snapshot(self, logical_key: str, local_path: Path) -> None:
        with open(local_path, "rb") as stream:
            self._client.upload_fileobj(stream, self._bucket, self.physical_key(logical_key))

    def download_snapshot(self, logical_key: str, local_path: Path) -> None:
        try:
            with open(local_path, "wb") as stream:
                self._client.download_fileobj(self._bucket, self.physical_key(logical_key), stream)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NoSuchBucket"}:
                raise SnapshotNotFoundError(logical_key) from error
            raise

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


def oss_credentials_present() -> bool:
    """Cheap env check: the node warns and skips backups without OSS credentials."""

    from configs import dify_config

    return bool(
        dify_config.JDCLOUD_OSS_ACCESS_KEY
        and dify_config.JDCLOUD_OSS_SECRET_KEY
        and dify_config.JDCLOUD_OSS_BUCKET_NAME
    )


def build_snapshot_oss() -> SnapshotOSS | None:
    """Construct the shared OSS adapter; None when credentials are missing.

    Construction pings the bucket (``head_bucket``), so callers build lazily and
    only once per process; a construction failure surfaces to the caller as an
    IO error rather than being swallowed here.
    """

    if not oss_credentials_present():
        return None
    from extensions.storage.jdcloud_oss_storage import JDCloudOSSStorage

    return SnapshotOSS(JDCloudOSSStorage())

"""Pack an App's workspace into a streamed tar.zst snapshot and upload it.

Snapshot scope (contract §1): only ``claude/`` and ``workspace/`` under
``{apps_root}/{role}/{app_id}`` — ``attachments/`` and ``runtime/`` are
excluded, and the archive's top level is exactly those two directory entries.
Packing streams (``tarfile`` mode ``w|`` into a zstd stream writer) so large
workspaces never sit in memory; the temp archive lives next to the app root so
the upload source and the data are on one filesystem.

Retention (contract §4): keep the newest ``retain_count`` objects per
``{app_id}/{role}`` prefix and delete anything older than ``retention_days``;
the timestamp in the key (node-local UTC, ``yyyyMMdd-HHmmss``) is the sort key,
with ``LastModified`` as the fallback for unparsable names.
"""

from __future__ import annotations

import logging
import os
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import zstandard as zstd

from core.agent_sdk.node.workspace_backup.oss import SnapshotObject, SnapshotOSS

logger = logging.getLogger(__name__)

BACKUP_KEY_PREFIX = "agent-workspace-backup"
SNAPSHOT_SUBDIRS = ("claude", "workspace")
ARCHIVE_SUFFIX = ".tar.zst"
TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"


class BackupIOError(Exception):
    """Packing or uploading failed; surfaces as ``backup_io_error``."""


class NothingToBackupError(Exception):
    """No ``claude/`` or ``workspace/`` dir under app_root — nothing to snapshot; NOT an error."""


class BackupTooLargeError(Exception):
    """The workspace exceeds the configured backup size cap; surfaces as ``backup_too_large``."""


@dataclass(frozen=True)
class SnapshotResult:
    snapshot_key: str
    size_bytes: int
    time: str


def _tree_size_bytes(root: Path) -> int:
    """Sum of file sizes under ``root`` (unreadable entries tolerated as 0)."""
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            try:
                total += (Path(dirpath) / name).stat().st_size
            except OSError:
                continue
    return total


def snapshot_prefix(node_id: str, app_id: str, role: str) -> str:
    return f"{BACKUP_KEY_PREFIX}/{node_id}/{app_id}/{role}/"


def snapshot_key(node_id: str, app_id: str, role: str, moment: datetime) -> str:
    return f"{snapshot_prefix(node_id, app_id, role)}{moment.strftime(TIMESTAMP_FORMAT)}{ARCHIVE_SUFFIX}"


def _parse_key_timestamp(logical_key: str) -> datetime | None:
    name = logical_key.rsplit("/", 1)[-1]
    if not name.endswith(ARCHIVE_SUFFIX):
        return None
    try:
        return datetime.strptime(name[: -len(ARCHIVE_SUFFIX)], TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


def pack_snapshot(
    *,
    app_root: str | Path,
    app_id: str,
    role: str,
    node_id: str,
    oss: SnapshotOSS,
    now: datetime | None = None,
    max_bytes: int = 0,
    progress=None,
) -> SnapshotResult:
    """Tar + zst the app's ``claude/`` and ``workspace/`` and upload the archive.

    ``max_bytes`` from ``AGENT_NODE_WORKSPACE_BACKUP_MAX_BYTES`` (0 = uncapped);
    workspaces above it are rejected with :class:`BackupTooLargeError` BEFORE any
    packing starts so a huge workspace can't eat all of the disk and network.
    ``progress(phase, done_bytes, total_bytes)`` (optional) receives "pack" and
    "upload" phase byte counters — total source bytes is computed up-front (the
    same pass that feeds the size gate), so pack percentage is exact.
    """

    root = Path(app_root)
    sources = [sub for sub in SNAPSHOT_SUBDIRS if (root / sub).is_dir()]
    if not sources:
        raise NothingToBackupError(f"no claude/ or workspace/ directory under {root}")
    total_source = sum(_tree_size_bytes(root / sub) for sub in sources)
    if max_bytes > 0 and total_source > max_bytes:
        raise BackupTooLargeError(
            f"workspace for {app_id}/{role} is {total_source} bytes — exceeds {max_bytes} backup cap"
        )
    moment = now or datetime.now(UTC)
    key = snapshot_key(node_id, app_id, role, moment)

    fd, temp_name = tempfile.mkstemp(prefix=".workspace-backup-", suffix=ARCHIVE_SUFFIX, dir=root.parent)
    os.close(fd)
    temp_path = Path(temp_name)
    size_bytes = 0
    try:
        packed = 0
        with open(temp_path, "wb") as raw:
            compressor = zstd.ZstdCompressor(level=3)
            with compressor.stream_writer(raw) as zstream:
                with tarfile.open(fileobj=zstream, mode="w|") as tar:
                    for sub in sources:
                        base = root / sub
                        for dirpath, dirnames, filenames in os.walk(base):
                            dirnames.sort()
                            filenames.sort()
                            tar.add(dirpath, arcname=Path(sub) / Path(dirpath).relative_to(base), recursive=False)
                            for name in filenames:
                                fpath = Path(dirpath) / name
                                tar.add(fpath, arcname=Path(sub) / fpath.relative_to(base))
                                packed += fpath.stat().st_size
                                if progress is not None:
                                    progress("pack", packed, total_source)
        size_bytes = temp_path.stat().st_size
        upload_cb = None
        if progress is not None:
            upload_cb = lambda done, total: progress("upload", done, total)  # noqa: E731
        oss.put_snapshot(key, temp_path, progress_cb=upload_cb)
    except BackupIOError:
        raise
    except Exception as error:
        logger.warning("workspace snapshot failed for %s/%s: %s", app_id, role, error, exc_info=True)
        raise BackupIOError(f"failed to pack or upload snapshot for {app_id}/{role}") from error
    finally:
        temp_path.unlink(missing_ok=True)

    return SnapshotResult(
        snapshot_key=key,
        size_bytes=size_bytes,
        time=moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def retention_cleanup(
    *,
    node_id: str,
    app_id: str,
    role: str,
    oss: SnapshotOSS,
    retain_count: int,
    retention_days: int,
    now: datetime | None = None,
) -> list[str]:
    """Delete snapshots beyond the newest ``retain_count`` or older than ``retention_days``.

    Returns the deleted logical keys. Individual delete failures are logged and
    skipped so one bad object never blocks the sweep (or the snapshot that
    triggered it).
    """

    objects = oss.list_snapshots(snapshot_prefix(node_id, app_id, role))
    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(days=retention_days)
    epoch = datetime.fromtimestamp(0, tz=UTC)

    ordered = sorted(
        objects,
        key=lambda entry: (_parse_key_timestamp(entry.logical_key) or epoch, entry.logical_key),
        reverse=True,
    )

    def over_age(entry: SnapshotObject) -> bool:
        timestamp = _parse_key_timestamp(entry.logical_key)
        if timestamp is None and entry.last_modified is not None:
            timestamp = entry.last_modified
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=UTC)
        return timestamp is not None and timestamp < cutoff

    deleted: list[str] = []
    for index, entry in enumerate(ordered):
        if index < retain_count and not over_age(entry):
            continue
        try:
            oss.delete_object(entry.logical_key)
            deleted.append(entry.logical_key)
        except Exception:
            logger.warning("failed to delete expired snapshot %s", entry.logical_key, exc_info=True)
    return deleted

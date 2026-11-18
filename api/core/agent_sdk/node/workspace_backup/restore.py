"""Restore an App workspace snapshot onto the node (contract §2.2).

Flow: download the archive -> extract into a staging dir on the same
filesystem as the target -> swap ``workspace/`` and ``claude/`` into place
with per-directory renames. Any failure before a directory's swap finishes
restores that directory's original content, and a failure midway through the
pair rolls the already-swapped directory back, so the live tree is never left
half-replaced.

After the swap the extracted trees are chowned to the App container UID so the
non-root Runner (G-9) can write them again — best-effort, mirroring
``DockerAppRuntime._ensure_mount_sources`` (an unprivileged dev node cannot
chown and tolerates the failure).
"""

from __future__ import annotations

import logging
import os
import shutil
import tarfile
import uuid
from pathlib import Path

import zstandard as zstd

from core.agent_sdk.node.workspace_backup.oss import SnapshotNotFoundError, SnapshotOSS
from core.agent_sdk.node.workspace_backup.snapshot import ARCHIVE_SUFFIX, TIMESTAMP_FORMAT, snapshot_prefix

logger = logging.getLogger(__name__)

SNAPSHOT_SUBDIRS = ("claude", "workspace")


class InvalidSnapshotKeyError(Exception):
    """The key does not belong to this node/app/role; surfaces as 400."""


class RestoreIOError(Exception):
    """Download/extract/swap failed; surfaces as ``restore_io_error``."""


def validate_snapshot_key(*, node_id: str, app_id: str, role: str, snapshot_key: str) -> None:
    """A restorable key is exactly one timestamped object under this prefix."""

    prefix = snapshot_prefix(node_id, app_id, role)
    if not snapshot_key.startswith(prefix) or not snapshot_key.endswith(ARCHIVE_SUFFIX):
        raise InvalidSnapshotKeyError(snapshot_key)
    tail = snapshot_key[len(prefix) : -len(ARCHIVE_SUFFIX)]
    if not tail or "/" in tail or "\\" in tail:
        raise InvalidSnapshotKeyError(snapshot_key)
    try:
        from datetime import datetime

        datetime.strptime(tail, TIMESTAMP_FORMAT)
    except ValueError as error:
        raise InvalidSnapshotKeyError(snapshot_key) from error


def _extract_archive(archive_path: Path, destination: Path) -> None:
    with open(archive_path, "rb") as raw:
        decompressor = zstd.ZstdDecompressor()
        with decompressor.stream_reader(raw) as zstream:
            # "data" filter (py3.12) rejects absolute/parent-escaping members,
            # device nodes and foreign ownership on its own.
            with tarfile.open(fileobj=zstream, mode="r|") as tar:
                tar.extractall(destination, filter="data")


def _chown_tree(path: Path, uid: int) -> None:
    """Hand a swapped-in tree back to the fixed container UID (best-effort)."""

    try:
        shutil.chown(path, user=uid, group=uid)
        for dirpath, dirnames, filenames in os.walk(path):
            for name in (*dirnames, *filenames):
                shutil.chown(os.path.join(dirpath, name), user=uid, group=uid)
    except (PermissionError, OSError):
        logger.warning("chown to container uid %d failed for %s", uid, path, exc_info=True)


def _container_uid() -> int:
    from configs import dify_config

    return dify_config.AGENT_APP_CONTAINER_UID


def _swap_one(src: Path | None, dst: Path, old: Path) -> None:
    """Replace ``dst`` with ``src`` (or remove ``dst`` when ``src`` is absent).

    On failure the original ``dst`` (parked at ``old``) is renamed back before
    the error propagates.
    """

    if dst.exists() or dst.is_symlink():
        os.rename(dst, old)
    if src is None:
        return
    try:
        os.rename(src, dst)
    except OSError:
        if old.exists():
            os.rename(old, dst)
        raise


def restore_snapshot(
    *,
    snapshot_key: str,
    node_id: str,
    app_id: str,
    role: str,
    app_root: str | Path,
    oss: SnapshotOSS,
    progress=None,
) -> None:
    """Restore one snapshot under ``app_root``.

    ``progress(phase, done_bytes, total_bytes)`` (optional) receives "download"
    (exact, object size from a HEAD) and "extract" (phase-only, 0/0).
    """

    validate_snapshot_key(node_id=node_id, app_id=app_id, role=role, snapshot_key=snapshot_key)
    root = Path(app_root)
    # Disaster recovery may target a freshly bound node whose app data dir does not
    # exist yet; create it before the swap so os.rename into root/claude|workspace
    # never fails with ENOENT.
    root.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:8]
    staging = root.parent / f".restore-{app_id}-{token}"
    staging.mkdir(parents=True, exist_ok=False)
    extracted = staging / "extracted"
    swapped: list[tuple[Path, Path]] = []  # (parked old dir, live dir) pairs to roll back
    try:
        archive_path = staging / f"snapshot{ARCHIVE_SUFFIX}"
        download_cb = None
        if progress is not None:
            download_cb = lambda done, total: progress("download", done, total)  # noqa: E731
        try:
            oss.download_snapshot(snapshot_key, archive_path, progress_cb=download_cb)
        except SnapshotNotFoundError:
            raise
        except Exception as error:
            raise RestoreIOError(f"failed to download {snapshot_key}") from error

        extracted.mkdir()
        if progress is not None:
            progress("extract", 0, 0)
        try:
            _extract_archive(archive_path, extracted)
        except Exception as error:
            raise RestoreIOError(f"failed to extract {snapshot_key}") from error

        try:
            for sub in SNAPSHOT_SUBDIRS:
                src = extracted / sub
                dst = root / sub
                old = root / f".restore-old-{sub}-{token}"
                _swap_one(src if src.exists() else None, dst, old)
                if old.exists():
                    swapped.append((old, dst))
        except OSError as error:
            for old, dst in reversed(swapped):
                try:
                    shutil.rmtree(dst, ignore_errors=True)
                    os.rename(old, dst)
                except OSError:
                    logger.error("rollback failed for %s (old data parked at %s)", dst, old, exc_info=True)
            raise RestoreIOError(f"failed to swap restored directories under {root}") from error

        for old, _dst in swapped:
            shutil.rmtree(old, ignore_errors=True)

        container_uid = _container_uid()
        for sub in SNAPSHOT_SUBDIRS:
            restored = root / sub
            if restored.is_dir():
                _chown_tree(restored, container_uid)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

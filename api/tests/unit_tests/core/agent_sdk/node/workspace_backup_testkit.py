"""Shared fakes for workspace backup unit tests.

``FakeSnapshotOSS`` implements the same interface as
:class:`core.agent_sdk.node.workspace_backup.oss.SnapshotOSS` but stores
objects in a dict, so packing/restoring runs end to end without JD Cloud.
Dates/timestamps used in tests: any fixed UTC ``datetime``.
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import zstandard as zstd

from core.agent_sdk.node.workspace_backup.oss import SnapshotNotFoundError, SnapshotObject


class FakeSnapshotOSS:
    def __init__(self, objects: dict[str, bytes] | None = None) -> None:
        self.store: dict[str, bytes] = dict(objects or {})
        self.last_modified: dict[str, object] = {}
        self.deleted: list[str] = []

    def put_snapshot(self, logical_key: str, local_path: Path, progress_cb=None) -> None:
        self.store[logical_key] = Path(local_path).read_bytes()

    def download_snapshot(self, logical_key: str, local_path: Path, progress_cb=None) -> None:
        if logical_key not in self.store:
            raise SnapshotNotFoundError(logical_key)
        Path(local_path).write_bytes(self.store[logical_key])

    def list_snapshots(self, logical_prefix: str) -> list[SnapshotObject]:
        return [
            SnapshotObject(
                logical_key=key,
                last_modified=self.last_modified.get(key),
                size=len(payload),
            )
            for key, payload in sorted(self.store.items())
            if key.startswith(logical_prefix)
        ]

    def delete_object(self, logical_key: str) -> None:
        self.deleted.append(logical_key)
        self.store.pop(logical_key, None)


def make_archive(files: dict[str, bytes]) -> bytes:
    """Build an in-memory .tar.zst blob from {arcname: content}."""

    raw = io.BytesIO()
    compressor = zstd.ZstdCompressor(level=3)
    # closefd=False: BytesIO must stay open for .getvalue() after the stream closes.
    with compressor.stream_writer(raw, closefd=False) as zstream:
        with tarfile.open(fileobj=zstream, mode="w|") as tar:
            for arcname in sorted(files):
                content = files[arcname]
                info = tarfile.TarInfo(arcname)
                info.size = len(content)
                info.type = tarfile.REGTYPE
                tar.addfile(info, io.BytesIO(content))
    return raw.getvalue()


def read_archive(blob: bytes) -> dict[str, bytes]:
    """Decompress a .tar.zst blob back into {arcname: content} for regular files."""

    raw = io.BytesIO()
    decompressor = zstd.ZstdDecompressor()
    with decompressor.stream_reader(io.BytesIO(blob)) as zstream:
        raw.write(zstream.read())
    raw.seek(0)
    entries: dict[str, bytes] = {}
    with tarfile.open(fileobj=raw, mode="r:") as tar:
        for member in tar.getmembers():
            if member.isfile():
                extracted = tar.extractfile(member)
                entries[member.name] = extracted.read() if extracted is not None else b""
            else:
                entries[member.name] = b""
    return entries


def write_app_tree(root: Path, files: dict[str, bytes]) -> None:
    """Materialize {relative path: content} under root, creating parents."""

    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

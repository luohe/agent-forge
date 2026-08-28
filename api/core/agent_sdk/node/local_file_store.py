"""LocalFileStore — the Node Agent's contained view of one App's host files (§3.5 / §4).

The Node Agent reads and writes an App's workspace/claude directories directly on
the host, without going through the Runner container, so it works even in
maintenance mode (contract §4). This makes containment the security boundary:
every path is resolved with ``os.path.realpath`` and must land inside
``/data/agent-apps/{app_id}`` — traversal (``../``), absolute paths, and symlink
escapes all raise :class:`PathOutsideApp`.

Upload naming (§3.5): uploads go under ``workspace/uploads`` with the sanitized
original basename; a name clash appends ``-v1``, ``-v2``, …; files are written
0755. Maintenance mode (over-quota, §3.3) permits only ``list`` / ``read`` /
``delete`` — ``write`` raises ``PermissionError``.

Backend-neutral: no ``claude_agent_sdk`` / ``docker`` import here.
"""

from __future__ import annotations

import os
from pathlib import Path

from core.agent_sdk.exceptions import PathOutsideApp

_UPLOADS_SUBDIR = "uploads"
_DEFAULT_FILE_MODE = 0o755


class LocalFileStore:
    """Path-contained file operations for one App's host data directory."""

    def __init__(self, *, app_id: str, data_path: str, maintenance: bool = False) -> None:
        self._app_id = app_id
        # The containment anchor is the real path of the App root, so symlinks in
        # the anchor itself are resolved once up-front.
        self._root = Path(os.path.realpath(data_path))
        self._maintenance = maintenance

    @property
    def root(self) -> Path:
        return self._root

    def resolve(self, rel_path: str) -> Path:
        """Resolve ``rel_path`` under the App root, rejecting any escape.

        Rejects absolute inputs, ``..`` traversal, and symlinks whose real target
        leaves the App root. Returns the resolved absolute path when contained.
        """
        if os.path.isabs(rel_path):
            raise PathOutsideApp(f"absolute path not allowed: {rel_path!r}")
        candidate = self._root / rel_path
        real = Path(os.path.realpath(candidate))
        if real != self._root and self._root not in real.parents:
            raise PathOutsideApp(f"path escapes app dir: {rel_path!r}")
        return real

    def list(self, rel_dir: str) -> list[str]:
        target = self.resolve(rel_dir)
        if not target.is_dir():
            return []
        return [entry.name for entry in target.iterdir()]

    def read(self, rel_path: str) -> bytes:
        return self.resolve(rel_path).read_bytes()

    def write(self, rel_path: str, content: bytes, *, mode: int = _DEFAULT_FILE_MODE) -> None:
        if self._maintenance:
            raise PermissionError(f"app {self._app_id} is in maintenance mode; writes are blocked")
        target = self.resolve(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        os.chmod(target, mode)

    def delete(self, rel_path: str) -> None:
        target = self.resolve(rel_path)
        target.unlink(missing_ok=True)

    def touch(self, rel_path: str) -> None:
        """Create an empty file (test/support helper; respects containment)."""
        target = self.resolve(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()

    def enforce_upload_naming(self, filename: str) -> str:
        """Return a contained ``uploads/<name>`` path, versioning on clash (§3.5).

        The input is reduced to its basename (defeating embedded separators), then
        ``-v1``/``-v2``/… is appended until the name is free.
        """
        safe_name = os.path.basename(filename) or "file"
        stem, ext = os.path.splitext(safe_name)
        candidate = f"{_UPLOADS_SUBDIR}/{safe_name}"
        version = 0
        while self.resolve(candidate).exists():
            version += 1
            candidate = f"{_UPLOADS_SUBDIR}/{stem}-v{version}{ext}"
        return candidate

    def init_app_dirs(self, *, uid: int | None = None) -> None:
        """Create workspace/claude/uploads and chown to the fixed UID (G-9).

        ``uid`` defaults to unset (tests run unprivileged); the Node Agent passes
        the container's fixed UID (1001) so the bind-mounted dirs are writable.
        """
        for sub in ("workspace", "claude", f"workspace/{_UPLOADS_SUBDIR}"):
            path = self._root / sub
            path.mkdir(parents=True, exist_ok=True)
            if uid is not None:
                os.chown(path, uid, uid)

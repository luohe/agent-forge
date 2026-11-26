"""Per-session standing trigger prompt, stored beside the Claude config dir.

The CLI applies ``--append-system-prompt`` only at process start and does not
restore it from the transcript. This file is the copy the runner reads on every
open — including ``/events`` and chat messages after a container restart — so
the instruction is present whenever a new CLI is launched. A live process keeps
the prompt it was started with.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_DIR_NAME = "trigger-instructions"


class TriggerInstructionStore:
    """One text file per session id under ``<claude_config_dir>/trigger-instructions``."""

    def __init__(self, claude_config_dir: str) -> None:
        self._root = Path(claude_config_dir) / _DIR_NAME

    def read(self, session_id: str) -> str | None:
        """Return the stored instruction, or ``None`` when this session has none."""
        path = self._path(session_id)
        if path is None:
            return None
        try:
            text = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return None
        except OSError:
            logger.warning("trigger instruction unreadable session_id=%s", session_id, exc_info=True)
            return None
        return text or None

    def write(self, session_id: str, instruction: str) -> None:
        """Replace the stored instruction. A blank value deletes the file."""
        path = self._path(session_id)
        if path is None:
            return
        text = instruction.strip()
        if not text:
            self._unlink(path, session_id)
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.name}.tmp")
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, path)
        except OSError:
            logger.warning("trigger instruction write failed session_id=%s", session_id, exc_info=True)

    def discard(self, session_id: str) -> None:
        """Remove the file. A missing file is success."""
        path = self._path(session_id)
        if path is None:
            return
        self._unlink(path, session_id)

    def _path(self, session_id: str) -> Path | None:
        if not _SESSION_ID_RE.fullmatch(session_id):
            logger.warning("ignoring trigger instruction for unsafe session_id=%r", session_id)
            return None
        return self._root / session_id

    @staticmethod
    def _unlink(path: Path, session_id: str) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            return
        except OSError:
            logger.warning("trigger instruction delete failed session_id=%s", session_id, exc_info=True)

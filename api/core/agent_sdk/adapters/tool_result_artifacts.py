"""Persist oversized tool results before they enter the Claude SDK protocol.

The Node transport still materializes the upstream response in this first phase.
This module protects the narrower SDK/CLI boundary: small results pass through
unchanged, while large results become a workspace artifact plus a bounded text
reference. No provider names or provider-specific response fields are inspected.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DEFAULT_INLINE_MAX_BYTES = 256 * 1024
_DEFAULT_PREVIEW_MAX_BYTES = 8 * 1024
_SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_OPEN_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
_CREATE_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW


class ToolResultArtifactStore:
    """Store complete oversized MCP results inside one session's workspace."""

    def __init__(
        self,
        workspace_root: str | Path,
        *,
        session_id: str,
        inline_max_bytes: int = _DEFAULT_INLINE_MAX_BYTES,
        preview_max_bytes: int = _DEFAULT_PREVIEW_MAX_BYTES,
    ) -> None:
        if inline_max_bytes <= 0 or preview_max_bytes <= 0:
            raise ValueError("tool result byte limits must be positive")
        self._workspace_root = Path(workspace_root)
        self._session_id = session_id
        self._inline_max_bytes = inline_max_bytes
        self._preview_max_bytes = preview_max_bytes

    async def transform(
        self,
        result: dict[str, Any],
        *,
        tool_name: str,
        tool_use_id: str | None,
    ) -> dict[str, Any]:
        """Return *result* unchanged when small; otherwise persist it completely."""
        serialized = _json_text(result).encode("utf-8")
        if len(serialized) <= self._inline_max_bytes:
            return result
        try:
            return await asyncio.to_thread(
                self._persist,
                result,
                serialized,
                tool_name=tool_name,
                tool_use_id=tool_use_id,
            )
        except OSError as error:
            # Falling back to the original result would recreate the SDK fatal
            # reader error this boundary is meant to prevent.
            logger.exception("tool result artifact write failed session=%s tool=%s", self._session_id, tool_name)
            return _error_result(f"tool result was too large and could not be saved: {error}")

    def _persist(
        self,
        result: dict[str, Any],
        serialized: bytes,
        *,
        tool_name: str,
        tool_use_id: str | None,
    ) -> dict[str, Any]:
        artifact_bytes, suffix, artifact_format = _artifact_payload(result, serialized)
        session_component = (
            self._session_id
            if _SAFE_SESSION_ID.fullmatch(self._session_id)
            else hashlib.sha256(self._session_id.encode("utf-8")).hexdigest()
        )
        relative_path = Path("tool-results") / session_component / f"{uuid.uuid4().hex}{suffix}"
        artifact_path = self._workspace_root / relative_path
        _atomic_write(self._workspace_root, relative_path, artifact_bytes)

        preview = _text_preview(result, self._preview_max_bytes)
        metadata: dict[str, Any] = {
            "type": "tool_result_artifact",
            "artifact_path": str(artifact_path),
            "workspace_path": relative_path.as_posix(),
            "artifact_format": artifact_format,
            "original_result_bytes": len(serialized),
            "artifact_bytes": len(artifact_bytes),
            "tool_name": tool_name,
            "tool_use_id": tool_use_id,
            "preview": preview,
            "preview_truncated": preview is not None and len(_utf8_bytes(preview)) < _text_size(result),
            "message": (
                "The complete tool result is stored at artifact_path. Use file tools or code to inspect, "
                "filter, or aggregate it. Narrow the original query with filters or pagination when possible."
            ),
        }
        return {
            "content": [{"type": "text", "text": _json_text(metadata)}],
            "is_error": bool(result.get("is_error", False)),
        }


def _artifact_payload(result: dict[str, Any], serialized: bytes) -> tuple[bytes, str, str]:
    """Use the raw text for the common single-text result; otherwise keep the envelope."""
    content = result.get("content")
    if (
        set(result).issubset({"content", "is_error"})
        and isinstance(content, list)
        and len(content) == 1
        and isinstance(content[0], dict)
        and content[0].get("type") == "text"
        and isinstance(content[0].get("text"), str)
    ):
        text = content[0]["text"]
        try:
            artifact_bytes = text.encode("utf-8")
        except UnicodeEncodeError:
            # Lone surrogates are legal in JSON strings but are not UTF-8 scalar
            # values. The escaped envelope preserves them losslessly.
            return serialized, ".json", "tool_result_json"
        suffix = ".json" if _is_json(text) else ".txt"
        return artifact_bytes, suffix, "json" if suffix == ".json" else "text"
    return serialized, ".json", "tool_result_json"


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return False
    return True


def _text_preview(result: dict[str, Any], max_bytes: int) -> str | None:
    content = result.get("content")
    if not isinstance(content, list):
        return None
    remaining = max_bytes
    chunks: list[bytes] = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
            continue
        encoded = _utf8_bytes(block["text"])
        if not encoded:
            continue
        if remaining > 0:
            chunks.append(encoded[:remaining])
            remaining -= len(chunks[-1])
        if remaining <= 0:
            break
    if not chunks:
        return None
    return b"\n".join(chunks).decode("utf-8", errors="ignore")


def _text_size(result: dict[str, Any]) -> int:
    content = result.get("content")
    if not isinstance(content, list):
        return 0
    return sum(
        len(_utf8_bytes(block["text"]))
        for block in content
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def _json_text(value: Any) -> str:
    """Serialize valid UTF-8 JSON, escaping lone surrogates when necessary."""
    text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(value, ensure_ascii=True, default=str, separators=(",", ":"))
    return text


def _utf8_bytes(text: str) -> bytes:
    """Keep previews valid UTF-8 while representing lone surrogates explicitly."""
    return text.encode("utf-8", errors="backslashreplace")


def _atomic_write(workspace_root: Path, relative_path: Path, payload: bytes) -> None:
    """Write below a real workspace root without following workspace symlinks."""
    root_fd = os.open(workspace_root, _OPEN_DIRECTORY_FLAGS)
    try:
        current_fd = os.dup(root_fd)
    finally:
        os.close(root_fd)
    temporary = f".tool-result-{uuid.uuid4().hex}.tmp"
    try:
        for component in relative_path.parent.parts:
            try:
                os.mkdir(component, 0o700, dir_fd=current_fd)
            except FileExistsError:
                pass
            following_fd = os.open(component, _OPEN_DIRECTORY_FLAGS, dir_fd=current_fd)
            os.close(current_fd)
            current_fd = following_fd
        file_fd = os.open(temporary, _CREATE_FILE_FLAGS, 0o600, dir_fd=current_fd)
        try:
            with os.fdopen(file_fd, "wb") as stream:
                stream.write(payload)
            os.replace(temporary, relative_path.name, src_dir_fd=current_fd, dst_dir_fd=current_fd)
        except BaseException:
            try:
                os.unlink(temporary, dir_fd=current_fd)
            except FileNotFoundError:
                pass
            raise
    finally:
        os.close(current_fd)


def _error_result(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "is_error": True}

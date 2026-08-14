from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Final

from core.agent_sdk.exceptions import WorkspacePathError

WORKSPACE_ROOT: Final[Path] = Path("/data/workspaces")
DEFAULT_CLAUDE_MD = "# Agent Workspace\n\nThis directory is owned by one Agent App.\n"


def workspace_root() -> Path:
    return Path(os.environ.get("AGENT_WORKSPACE_ROOT", str(WORKSPACE_ROOT)))


def ensure_workspace(app_id: str, *, root: Path | None = None) -> Path:
    _validate_app_id(app_id)
    root = root or workspace_root()
    workspace = (root / app_id).resolve()
    root_path = root.resolve()
    if root_path not in workspace.parents:
        raise WorkspacePathError(f"Workspace escapes root: {workspace}")

    workspace.mkdir(parents=True, exist_ok=True)
    claude_md = workspace / "CLAUDE.md"
    if not claude_md.exists():
        claude_md.write_text(DEFAULT_CLAUDE_MD)
    return workspace


def cleanup_workspace(app_id: str, *, root: Path | None = None) -> None:
    workspace = ensure_workspace(app_id, root=root)
    shutil.rmtree(workspace)


def _validate_app_id(app_id: str) -> None:
    if ".." in app_id or "/" in app_id or "\\" in app_id:
        raise WorkspacePathError(f"Invalid app_id: {app_id}")
    try:
        uuid.UUID(app_id)
    except ValueError as exc:
        raise WorkspacePathError(f"app_id is not a valid UUID: {app_id}") from exc

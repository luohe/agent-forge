from __future__ import annotations

from pathlib import Path

import pytest

from core.agent_sdk.exceptions import WorkspacePathError
from core.agent_sdk.workspace import cleanup_workspace, ensure_workspace

VALID_APP_ID = "550e8400-e29b-41d4-a716-446655440000"


def test_ensure_workspace_creates_app_directory_and_claude_md(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)

    assert workspace == tmp_path / VALID_APP_ID
    assert workspace.is_dir()
    assert (workspace / "CLAUDE.md").read_text() == "# Agent Workspace\n\nThis directory is owned by one Agent App.\n"


def test_ensure_workspace_is_idempotent(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)
    (workspace / "notes.txt").write_text("keep me")

    second_workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)

    assert second_workspace == workspace
    assert (workspace / "notes.txt").read_text() == "keep me"


@pytest.mark.parametrize("app_id", ["../escape", "abc/def", "abc\\def", "not-a-uuid"])
def test_ensure_workspace_rejects_path_traversal(app_id: str, tmp_path: Path) -> None:
    with pytest.raises(WorkspacePathError):
        ensure_workspace(app_id, root=tmp_path)


def test_cleanup_workspace_removes_only_valid_app_directory(tmp_path: Path) -> None:
    workspace = ensure_workspace(VALID_APP_ID, root=tmp_path)
    (workspace / "output.txt").write_text("done")

    cleanup_workspace(VALID_APP_ID, root=tmp_path)

    assert not workspace.exists()

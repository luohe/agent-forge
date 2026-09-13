from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from controllers.web import agent_workspace_audit


def test_published_workspace_audit_excludes_file_content(monkeypatch) -> None:
    log = Mock()
    monkeypatch.setattr(agent_workspace_audit, "logger", log)

    agent_workspace_audit.emit_published_workspace_mutation(
        app=SimpleNamespace(id="app-a", tenant_id="tenant-a"),
        end_user=SimpleNamespace(id="end-user-a"),
        operation="file.write",
        path="src/main.py",
        create_only=True,
    )

    extra = log.info.call_args.kwargs["extra"]
    assert extra == {
        "audit": True,
        "event": "published.workspace.file.write",
        "app_id": "app-a",
        "tenant_id": "tenant-a",
        "end_user_id": "end-user-a",
        "actor_type": "end_user",
        "surface": "published",
        "path": "src/main.py",
        "destination": None,
        "recursive": None,
        "overwrite": None,
        "create_only": True,
        "result": "success",
    }
    assert "content" not in extra

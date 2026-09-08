from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

from flask import Flask

from controllers.console.agent.preview_session_files import upload_preview_file
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


def test_upload_uses_trusted_preview_instance_key_and_persisted_path(app: Flask, monkeypatch) -> None:
    resolved = SimpleNamespace(
        key=RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW),
        node_id="node-a",
        local_data_path="/data/agent-apps/app-a",
        instance_id="instance-a",
        generation=3,
    )
    service = Mock()
    service.resolve_for_request.return_value = resolved
    client = Mock()
    client.upload.return_value = {"path": "workspace/uploads/a.txt"}
    monkeypatch.setattr("controllers.console.agent.preview_session_files._resolve_app_id", lambda **kwargs: "app-a")
    monkeypatch.setattr("controllers.console.agent.preview_session_files._build_instance_service", lambda: service)
    monkeypatch.setattr("controllers.console.agent.preview_session_files._build_node_client", lambda node_id: client)
    current_user = Mock(current_tenant_id="tenant-a")

    with app.test_request_context(
        "/agent/00000000-0000-0000-0000-0000000000a1/preview/sessions/files",
        method="POST",
        data={"file": (BytesIO(b"hello"), "a.txt")},
    ):
        body, status = upload_preview_file(
            current_user=current_user,
            agent_id=UUID("00000000-0000-0000-0000-0000000000a1"),
        )

    assert status == 200
    assert body == {"path": "workspace/uploads/a.txt"}
    assert service.resolve_for_request.call_args.kwargs["runtime_role"] is RuntimeRole.PREVIEW
    client.upload.assert_called_once_with(
        RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW),
        "a.txt",
        b"hello",
        instance_id="instance-a",
        generation=3,
    )

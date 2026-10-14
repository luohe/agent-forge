from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError
from werkzeug.exceptions import NotFound

from controllers.common.errors import InvalidArgumentError, NoFileUploadedError, TooManyFilesError
from controllers.web import web_ns
from controllers.web.agent_workspace import (
    PublishedWorkspaceCapabilitiesApi,
    PublishedWorkspaceDirectoryApi,
    PublishedWorkspaceEntriesApi,
    PublishedWorkspaceFileApi,
    PublishedWorkspaceMoveApi,
    PublishedWorkspaceRawApi,
    PublishedWorkspaceRenameApi,
    PublishedWorkspaceUploadApi,
    _translate_workspace_fault,
)
from controllers.web.error import (
    WorkspaceDirectoryNotEmptyHTTPError,
    WorkspaceEntryExistsHTTPError,
    WorkspaceEntryNotFoundHTTPError,
    WorkspaceEntryTypeConflictHTTPError,
    WorkspaceFileTooLargeHTTPError,
    WorkspaceInvalidPathHTTPError,
    WorkspaceIOConflictHTTPError,
    WorkspaceOperationTooLargeHTTPError,
    WorkspaceOperationUnsupportedHTTPError,
    WorkspaceRevisionConflictHTTPError,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.application.session_runtime.errors import AgentNotPublished, RuntimeTargetNotFound
from core.agent_sdk.application.workspace.contracts import WorkspaceRawFile
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceEntryTypeConflict,
    WorkspaceFileTooLarge,
    WorkspaceInvalidMove,
    WorkspaceInvalidPath,
    WorkspaceIOConflict,
    WorkspaceNotADirectory,
    WorkspaceNotAFile,
    WorkspaceOperationTooLarge,
    WorkspaceOperationUnsupported,
    WorkspaceRevisionConflict,
    WorkspaceRootOperationForbidden,
)

ENTRY = {
    "path": "src/main.py",
    "name": "main.py",
    "type": "file",
    "size": 5,
    "mtime": 123,
    "revision": "rev-1",
}


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-a", tenant_id="tenant-a")


def _end_user() -> SimpleNamespace:
    return SimpleNamespace(id="end-user-a", tenant_id="tenant-a")


def _facade(monkeypatch: pytest.MonkeyPatch) -> Mock:
    facade = Mock()
    monkeypatch.setattr(
        "controllers.web.agent_workspace.build_agent_workspace_facade",
        Mock(return_value=facade),
    )
    monkeypatch.setattr("controllers.web.agent_workspace.emit_published_workspace_mutation", Mock())
    return facade


def _urls_for(resource: type) -> set[str]:
    return {url for route in web_ns.resources if route.resource is resource for url in route.urls}


def test_published_workspace_routes_are_registered() -> None:
    assert _urls_for(PublishedWorkspaceCapabilitiesApi) == {"/agent/workspace/capabilities"}
    assert _urls_for(PublishedWorkspaceEntriesApi) == {"/agent/workspace/entries"}
    assert _urls_for(PublishedWorkspaceFileApi) == {"/agent/workspace/file"}
    assert _urls_for(PublishedWorkspaceRawApi) == {"/agent/workspace/raw"}
    assert _urls_for(PublishedWorkspaceUploadApi) == {"/agent/workspace/upload"}
    assert _urls_for(PublishedWorkspaceDirectoryApi) == {"/agent/workspace/directory"}
    assert _urls_for(PublishedWorkspaceRenameApi) == {"/agent/workspace/rename"}
    assert _urls_for(PublishedWorkspaceMoveApi) == {"/agent/workspace/move"}


def test_capabilities_returns_configured_limit_and_authorizes_workspace(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    facade = _facade(monkeypatch)
    facade.capabilities.return_value = {"file_max_bytes": 4096}
    monkeypatch.setattr(
        "controllers.web.agent_workspace.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES",
        4096,
    )

    with app.test_request_context("/api/agent/workspace/capabilities"):
        body, status = PublishedWorkspaceCapabilitiesApi().get(_app(), _end_user())

    assert (body, status) == ({"file_max_bytes": 4096}, 200)
    assert facade.capabilities.call_args.kwargs == {"file_max_bytes": 4096}
    assert facade.capabilities.call_args.args[0].role is RuntimeRole.PUBLISHED


def test_list_uses_authenticated_app_and_published_role(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.list_dir.return_value = {"path": "", "entries": [], "next_cursor": None, "truncated": False}

    with app.test_request_context("/api/agent/workspace/entries?limit=25"):
        body, status = PublishedWorkspaceEntriesApi().get(_app(), _end_user())

    assert status == 200
    assert body["entries"] == []
    runtime_request, path = facade.list_dir.call_args.args
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.requested_agent_id is None
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert runtime_request.principal.actor_id == "end-user-a"
    assert path.value == ""
    assert facade.list_dir.call_args.kwargs == {"cursor": None, "limit": 25}


def test_owner_mismatch_returns_hidden_404_before_facade(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)

    with app.test_request_context("/api/agent/workspace/entries"):
        with pytest.raises(NotFound) as exc_info:
            PublishedWorkspaceEntriesApi().get(_app(), SimpleNamespace(id="end-user-a", tenant_id="tenant-b"))

    assert exc_info.value.description == "Agent not found"
    facade.list_dir.assert_not_called()


def test_raw_read_preserves_bytes_and_cache_headers(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.read_file_raw.return_value = WorkspaceRawFile(
        content=b"raw", media_type="application/octet-stream", revision="rev-1"
    )

    with app.test_request_context("/api/agent/workspace/raw?path=asset.bin", headers={"If-None-Match": '"old"'}):
        response = PublishedWorkspaceRawApi().get(_app(), _end_user())

    assert response.data == b"raw"
    assert response.headers["ETag"] == '"rev-1"'
    assert response.headers["Cache-Control"] == "private, no-cache"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert facade.read_file_raw.call_args.kwargs == {"if_none_match": '"old"'}
    assert facade.read_file_raw.call_args.args[0].role is RuntimeRole.PUBLISHED


def test_write_builds_command_and_audits_without_content(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.write_file.return_value = ENTRY
    audit = Mock()
    monkeypatch.setattr("controllers.web.agent_workspace.emit_published_workspace_mutation", audit)

    with app.test_request_context(
        "/api/agent/workspace/file",
        method="PUT",
        json={"path": "src/main.py", "content": "secret", "create_only": True},
    ):
        body, status = PublishedWorkspaceFileApi().put(_app(), _end_user())

    assert (body, status) == (ENTRY, 200)
    runtime_request, command = facade.write_file.call_args.args
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert command.path.value == "src/main.py"
    assert command.content == b"secret"
    assert command.create_only is True
    audit.assert_called_once_with(
        app=_app(),
        end_user=_end_user(),
        operation="file.write",
        path="src/main.py",
        create_only=True,
    )
    assert "content" not in audit.call_args.kwargs


def test_write_rejects_utf8_content_above_configured_byte_limit(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    monkeypatch.setattr(
        "controllers.web.agent_workspace.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES",
        3,
    )
    with app.test_request_context(
        "/api/agent/workspace/file",
        method="PUT",
        json={"path": "note.txt", "content": "你好"},
    ):
        with pytest.raises(WorkspaceFileTooLargeHTTPError):
            PublishedWorkspaceFileApi().put(_app(), _end_user())

    facade.write_file.assert_not_called()


def test_upload_uses_published_facade_and_audits_metadata_only(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.upload_file.return_value = {**ENTRY, "path": "assets/report.txt", "name": "report.txt"}
    audit = Mock()
    monkeypatch.setattr("controllers.web.agent_workspace.emit_published_workspace_mutation", audit)

    with app.test_request_context(
        "/api/agent/workspace/upload",
        method="POST",
        data={"parent_path": "assets", "file": (BytesIO(b"secret"), "report.txt")},
    ):
        body, status = PublishedWorkspaceUploadApi().post(_app(), _end_user())

    assert status == 201
    assert body["path"] == "assets/report.txt"
    runtime_request, command = facade.upload_file.call_args.args
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert command.path.value == "assets/report.txt"
    assert command.content == b"secret"
    assert command.create_only is True
    audit.assert_called_once_with(app=_app(), end_user=_end_user(), operation="file.upload", path="assets/report.txt")
    assert "content" not in audit.call_args.kwargs


def test_upload_rejects_missing_file_extra_files_and_missing_parent(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    facade = _facade(monkeypatch)

    with app.test_request_context(
        "/api/agent/workspace/upload",
        method="POST",
        data={"parent_path": "assets"},
    ):
        with pytest.raises(NoFileUploadedError):
            PublishedWorkspaceUploadApi().post(_app(), _end_user())

    with app.test_request_context(
        "/api/agent/workspace/upload",
        method="POST",
        data={"file": (BytesIO(b"secret"), "report.txt")},
    ):
        with pytest.raises(InvalidArgumentError) as exc_info:
            PublishedWorkspaceUploadApi().post(_app(), _end_user())
    assert exc_info.value.error_code == "invalid_param"

    with app.test_request_context(
        "/api/agent/workspace/upload",
        method="POST",
        data={
            "parent_path": "assets",
            "file": (BytesIO(b"one"), "one.txt"),
            "extra": (BytesIO(b"two"), "two.txt"),
        },
    ):
        with pytest.raises(TooManyFilesError):
            PublishedWorkspaceUploadApi().post(_app(), _end_user())

    facade.upload_file.assert_not_called()


def test_directory_rename_move_and_delete_use_published_facade(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.create_directory.return_value = {**ENTRY, "path": "src", "name": "src", "type": "directory", "size": None}
    facade.delete_directory.return_value = {"deleted": True}
    facade.rename.return_value = {**ENTRY, "path": "src/renamed.py", "name": "renamed.py"}
    facade.move.return_value = {**ENTRY, "path": "dst/main.py"}

    with app.test_request_context("/api/agent/workspace/directory", method="POST", json={"path": "src"}):
        PublishedWorkspaceDirectoryApi().post(_app(), _end_user())
    with app.test_request_context("/api/agent/workspace/directory?path=src&recursive=true", method="DELETE"):
        PublishedWorkspaceDirectoryApi().delete(_app(), _end_user())
    with app.test_request_context(
        "/api/agent/workspace/rename",
        method="POST",
        json={"path": "src/main.py", "new_name": "renamed.py"},
    ):
        PublishedWorkspaceRenameApi().post(_app(), _end_user())
    with app.test_request_context(
        "/api/agent/workspace/move",
        method="POST",
        json={"source": "src/main.py", "destination": "dst/main.py"},
    ):
        PublishedWorkspaceMoveApi().post(_app(), _end_user())

    assert facade.create_directory.call_args.args[0].role is RuntimeRole.PUBLISHED
    assert facade.delete_directory.call_args.args[1].recursive is True
    assert facade.rename.call_args.args[1].new_name == "renamed.py"
    assert facade.move.call_args.args[1].destination.value == "dst/main.py"


def test_payload_rejects_identity_spoofing(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)

    with app.test_request_context(
        "/api/agent/workspace/file",
        method="PUT",
        json={"path": "a", "content": "x", "role": "preview", "app_id": "app-b"},
    ):
        with pytest.raises(ValidationError):
            PublishedWorkspaceFileApi().put(_app(), _end_user())

    facade.write_file.assert_not_called()


def test_path_validation_is_translated_before_facade(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)

    with app.test_request_context("/api/agent/workspace/file?path=../secret"):
        with pytest.raises(WorkspaceInvalidPathHTTPError):
            PublishedWorkspaceFileApi().get(_app(), _end_user())

    facade.read_file.assert_not_called()


def test_unpublished_and_unknown_agent_return_identical_404() -> None:
    faults = []
    for error in (AgentNotPublished("unpublished"), RuntimeTargetNotFound("unknown")):
        with pytest.raises(NotFound) as exc_info:
            _translate_workspace_fault(lambda error=error: (_ for _ in ()).throw(error))
        faults.append((exc_info.value.code, exc_info.value.description))

    assert faults == [(404, "Agent not found"), (404, "Agent not found")]


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        (WorkspaceInvalidPath("bad"), WorkspaceInvalidPathHTTPError),
        (WorkspaceRootOperationForbidden("root"), WorkspaceInvalidPathHTTPError),
        (WorkspaceInvalidMove("move"), WorkspaceInvalidPathHTTPError),
        (WorkspaceEntryNotFound("missing"), WorkspaceEntryNotFoundHTTPError),
        (WorkspaceDestinationExists("exists"), WorkspaceEntryExistsHTTPError),
        (WorkspaceDirectoryNotEmpty("nonempty"), WorkspaceDirectoryNotEmptyHTTPError),
        (WorkspaceEntryTypeConflict("type"), WorkspaceEntryTypeConflictHTTPError),
        (WorkspaceNotAFile("type"), WorkspaceEntryTypeConflictHTTPError),
        (WorkspaceNotADirectory("type"), WorkspaceEntryTypeConflictHTTPError),
        (WorkspaceIOConflict("io"), WorkspaceIOConflictHTTPError),
        (WorkspaceFileTooLarge("file"), WorkspaceFileTooLargeHTTPError),
        (WorkspaceOperationTooLarge("large"), WorkspaceOperationTooLargeHTTPError),
        (WorkspaceOperationUnsupported("unsupported"), WorkspaceOperationUnsupportedHTTPError),
        (WorkspaceRevisionConflict("changed"), WorkspaceRevisionConflictHTTPError),
    ],
)
def test_workspace_faults_map_to_stable_web_errors(fault: Exception, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        _translate_workspace_fault(lambda: (_ for _ in ()).throw(fault))

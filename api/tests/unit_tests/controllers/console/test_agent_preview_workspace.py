from __future__ import annotations

from inspect import unwrap
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError
from werkzeug.exceptions import NotFound

from controllers.common.agent_workspace_wire import (
    WorkspaceDirectoryCreatePayload,
    WorkspaceDirectoryDeleteQuery,
    WorkspaceEntriesQuery,
    WorkspaceFileWritePayload,
    WorkspaceMovePayload,
    WorkspaceRenamePayload,
)
from controllers.common.errors import InvalidArgumentError, NoFileUploadedError, TooManyFilesError
from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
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
from controllers.console.agent.preview_workspace import (
    PreviewWorkspaceCapabilitiesApi,
    PreviewWorkspaceDirectoryApi,
    PreviewWorkspaceEntriesApi,
    PreviewWorkspaceFileApi,
    PreviewWorkspaceMoveApi,
    PreviewWorkspaceRawApi,
    PreviewWorkspaceRenameApi,
    PreviewWorkspaceUploadApi,
    _translate_workspace_fault,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeTargetNotFound,
)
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
from models import Account

AGENT_ID = "00000000-0000-0000-0000-0000000000a1"
ENTRY = {
    "path": "src/main.py",
    "name": "main.py",
    "type": "file",
    "size": 5,
    "mtime": 123,
    "revision": "rev-1",
}


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def _account() -> Account:
    account = Account(name="Tester", email="tester@example.com")
    account._current_tenant = SimpleNamespace(id="tenant-a")
    return account


def _facade(monkeypatch: pytest.MonkeyPatch) -> Mock:
    facade = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.preview_workspace.build_agent_workspace_facade",
        Mock(return_value=facade),
    )
    return facade


def test_preview_workspace_routes_are_registered() -> None:
    assert _urls_for(PreviewWorkspaceCapabilitiesApi) == {"/agent/<uuid:agent_id>/preview/workspace/capabilities"}
    assert _urls_for(PreviewWorkspaceEntriesApi) == {"/agent/<uuid:agent_id>/preview/workspace/entries"}
    assert _urls_for(PreviewWorkspaceFileApi) == {"/agent/<uuid:agent_id>/preview/workspace/file"}
    assert _urls_for(PreviewWorkspaceRawApi) == {"/agent/<uuid:agent_id>/preview/workspace/raw"}
    assert _urls_for(PreviewWorkspaceUploadApi) == {"/agent/<uuid:agent_id>/preview/workspace/upload"}
    assert _urls_for(PreviewWorkspaceDirectoryApi) == {"/agent/<uuid:agent_id>/preview/workspace/directory"}
    assert _urls_for(PreviewWorkspaceRenameApi) == {"/agent/<uuid:agent_id>/preview/workspace/rename"}
    assert _urls_for(PreviewWorkspaceMoveApi) == {"/agent/<uuid:agent_id>/preview/workspace/move"}


def test_capabilities_returns_configured_limit_and_authorizes_workspace(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    facade = _facade(monkeypatch)
    facade.capabilities.return_value = {"file_max_bytes": 4096}
    monkeypatch.setattr(
        "controllers.console.agent.preview_workspace.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES",
        4096,
    )

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/capabilities"):
        body, status = unwrap(PreviewWorkspaceCapabilitiesApi().get)(
            PreviewWorkspaceCapabilitiesApi(), current_user=_account(), agent_id=AGENT_ID
        )

    assert (body, status) == ({"file_max_bytes": 4096}, 200)
    assert facade.capabilities.call_args.kwargs == {"file_max_bytes": 4096}
    assert facade.capabilities.call_args.args[0].role.value == "preview"


def test_list_passes_trusted_preview_identity_and_pagination(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.list_dir.return_value = {
        "path": "src",
        "entries": [ENTRY],
        "next_cursor": "next",
        "truncated": True,
    }
    api = PreviewWorkspaceEntriesApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/entries?path=src&cursor=cursor-a&limit=25"):
        body, status = unwrap(api.get)(api, current_user=_account(), agent_id=AGENT_ID)

    assert status == 200
    assert body["entries"] == [ENTRY]
    assert body["next_cursor"] == "next"
    runtime_request, path = facade.list_dir.call_args.args
    assert runtime_request.role.value == "preview"
    assert runtime_request.principal.tenant_id == "tenant-a"
    assert runtime_request.principal.actor_id == _account().id or runtime_request.principal.actor_type == "account"
    assert runtime_request.requested_agent_id == AGENT_ID
    assert path.value == "src"
    assert facade.list_dir.call_args.kwargs == {"cursor": "cursor-a", "limit": 25}


def test_root_list_and_file_read_serialize_success(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.list_dir.return_value = {"path": "", "entries": [], "next_cursor": None, "truncated": False}
    facade.read_file.return_value = {
        **ENTRY,
        "binary": False,
        "media_type": "text/plain",
        "editable": True,
        "truncated": False,
    }

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/entries"):
        list_body, list_status = unwrap(PreviewWorkspaceEntriesApi().get)(
            PreviewWorkspaceEntriesApi(), current_user=_account(), agent_id=AGENT_ID
        )
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/file?path=src/main.py"):
        read_body, read_status = unwrap(PreviewWorkspaceFileApi().get)(
            PreviewWorkspaceFileApi(), current_user=_account(), agent_id=AGENT_ID
        )

    assert (list_body, list_status) == (
        {"path": "", "entries": [], "next_cursor": None, "truncated": False},
        200,
    )
    assert read_status == 200
    assert "text" not in read_body
    assert read_body["media_type"] == "text/plain"
    assert read_body["editable"] is True
    assert facade.list_dir.call_args.args[1].value == ""
    assert facade.read_file.call_args.args[1].value == "src/main.py"


def test_raw_read_preserves_bytes_and_cache_headers(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.read_file_raw.return_value = WorkspaceRawFile(content=b"raw", media_type="text/plain", revision="rev-1")

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/raw?path=note.txt", headers={"If-None-Match": '"old"'}
    ):
        response = unwrap(PreviewWorkspaceRawApi().get)(
            PreviewWorkspaceRawApi(), current_user=_account(), agent_id=AGENT_ID
        )

    assert response.data == b"raw"
    assert response.headers["ETag"] == '"rev-1"'
    assert response.headers["Cache-Control"] == "private, no-cache"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert facade.read_file_raw.call_args.kwargs == {"if_none_match": '"old"'}
    assert facade.read_file_raw.call_args.args[0].role.value == "preview"


def test_file_write_builds_command_and_serializes_entry(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.write_file.return_value = ENTRY
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/file",
        method="PUT",
        json={"path": "src/main.py", "content": "hello", "create_only": True, "expected_revision": "rev-1"},
    ):
        body, status = unwrap(PreviewWorkspaceFileApi().put)(
            PreviewWorkspaceFileApi(), current_user=_account(), agent_id=AGENT_ID
        )

    assert (body, status) == (ENTRY, 200)
    command = facade.write_file.call_args.args[1]
    assert command.path.value == "src/main.py"
    assert command.content == b"hello"
    assert command.create_only is True
    assert command.expected_revision == "rev-1"


def test_write_rejects_utf8_content_above_configured_byte_limit(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    monkeypatch.setattr(
        "controllers.console.agent.preview_workspace.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES",
        3,
    )
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/file",
        method="PUT",
        json={"path": "note.txt", "content": "你好"},
    ):
        with pytest.raises(WorkspaceFileTooLargeHTTPError):
            unwrap(PreviewWorkspaceFileApi().put)(PreviewWorkspaceFileApi(), current_user=_account(), agent_id=AGENT_ID)

    facade.write_file.assert_not_called()


def test_upload_builds_create_only_workspace_command(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.upload_file.return_value = {**ENTRY, "path": "assets/report.txt", "name": "report.txt"}

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/upload",
        method="POST",
        data={"parent_path": "assets", "file": (BytesIO(b"payload"), "report.txt")},
    ):
        body, status = unwrap(PreviewWorkspaceUploadApi().post)(
            PreviewWorkspaceUploadApi(), current_user=_account(), agent_id=AGENT_ID
        )

    assert status == 201
    assert body["path"] == "assets/report.txt"
    runtime_request, command = facade.upload_file.call_args.args
    assert runtime_request.role.value == "preview"
    assert command.path.value == "assets/report.txt"
    assert command.content == b"payload"
    assert command.create_only is True


def test_upload_rejects_missing_file_extra_files_and_missing_parent(
    app: Flask, monkeypatch: pytest.MonkeyPatch
) -> None:
    facade = _facade(monkeypatch)
    api = PreviewWorkspaceUploadApi()
    account = _account()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/upload",
        method="POST",
        data={"parent_path": "assets"},
    ):
        with pytest.raises(NoFileUploadedError):
            unwrap(api.post)(api, current_user=account, agent_id=AGENT_ID)

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/upload",
        method="POST",
        data={"file": (BytesIO(b"payload"), "report.txt")},
    ):
        with pytest.raises(InvalidArgumentError) as exc_info:
            unwrap(api.post)(api, current_user=account, agent_id=AGENT_ID)
    assert exc_info.value.error_code == "invalid_param"

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/upload",
        method="POST",
        data={
            "parent_path": "assets",
            "file": (BytesIO(b"one"), "one.txt"),
            "extra": (BytesIO(b"two"), "two.txt"),
        },
    ):
        with pytest.raises(TooManyFilesError):
            unwrap(api.post)(api, current_user=account, agent_id=AGENT_ID)

    facade.upload_file.assert_not_called()


def test_upload_rejects_unsafe_filename_and_oversized_content(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    monkeypatch.setattr(
        "controllers.console.agent.preview_workspace.dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES",
        4,
    )
    for filename, content in (("../secret", b"x"), ("large.bin", b"x" * 5)):
        with app.test_request_context(
            f"/agent/{AGENT_ID}/preview/workspace/upload",
            method="POST",
            data={"parent_path": "assets", "file": (BytesIO(content), filename)},
        ):
            with pytest.raises((WorkspaceInvalidPathHTTPError, WorkspaceFileTooLargeHTTPError)):
                unwrap(PreviewWorkspaceUploadApi().post)(
                    PreviewWorkspaceUploadApi(), current_user=_account(), agent_id=AGENT_ID
                )
    facade.upload_file.assert_not_called()


def test_directory_create_delete_rename_and_move_build_commands(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.create_directory.return_value = {**ENTRY, "path": "src", "name": "src", "type": "directory", "size": None}
    facade.delete_directory.return_value = {"deleted": True}
    facade.rename.return_value = {**ENTRY, "path": "src/renamed.py", "name": "renamed.py"}
    facade.move.return_value = {**ENTRY, "path": "dst/main.py"}

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/directory", method="POST", json={"path": "src", "parents": True}
    ):
        _, create_status = unwrap(PreviewWorkspaceDirectoryApi().post)(
            PreviewWorkspaceDirectoryApi(), current_user=_account(), agent_id=AGENT_ID
        )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/directory?path=src&recursive=true", method="DELETE"
    ):
        delete_body, delete_status = unwrap(PreviewWorkspaceDirectoryApi().delete)(
            PreviewWorkspaceDirectoryApi(), current_user=_account(), agent_id=AGENT_ID
        )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/rename",
        method="POST",
        json={"path": "src/main.py", "new_name": "renamed.py", "overwrite": True},
    ):
        unwrap(PreviewWorkspaceRenameApi().post)(
            PreviewWorkspaceRenameApi(), current_user=_account(), agent_id=AGENT_ID
        )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/workspace/move",
        method="POST",
        json={"source": "src/main.py", "destination": "dst/main.py", "overwrite": True},
    ):
        unwrap(PreviewWorkspaceMoveApi().post)(PreviewWorkspaceMoveApi(), current_user=_account(), agent_id=AGENT_ID)

    assert create_status == 201
    assert (delete_body, delete_status) == ({"deleted": True}, 200)
    assert facade.create_directory.call_args.args[1].path.value == "src"
    assert facade.create_directory.call_args.args[1].parents is True
    assert facade.delete_directory.call_args.args[1].recursive is True
    assert facade.rename.call_args.args[1].new_name == "renamed.py"
    assert facade.rename.call_args.args[1].overwrite is True
    assert facade.move.call_args.args[1].destination.value == "dst/main.py"
    assert facade.move.call_args.args[1].overwrite is True


def test_payload_and_query_schemas_forbid_invalid_input() -> None:
    with pytest.raises(ValidationError):
        WorkspaceEntriesQuery.model_validate({"limit": 0})
    with pytest.raises(ValidationError):
        WorkspaceFileWritePayload.model_validate({"path": "a", "content": "x", "extra": True})
    with pytest.raises(ValidationError):
        WorkspaceDirectoryCreatePayload.model_validate({})
    with pytest.raises(ValidationError):
        WorkspaceRenamePayload.model_validate({"path": "a", "new_name": ""})
    with pytest.raises(ValidationError):
        WorkspaceMovePayload.model_validate({"source": "a"})
    with pytest.raises(ValidationError):
        WorkspaceFileWritePayload.model_validate({"path": "a", "content": "x", "create_only": "false"})
    with pytest.raises(ValidationError):
        WorkspaceDirectoryCreatePayload.model_validate({"path": "a", "parents": 1})
    with pytest.raises(ValidationError):
        WorkspaceRenamePayload.model_validate({"path": "a", "new_name": "b", "overwrite": "true"})
    with pytest.raises(ValidationError):
        WorkspaceMovePayload.model_validate({"source": "a", "destination": "b", "overwrite": 1})
    assert WorkspaceDirectoryDeleteQuery.model_validate({"path": "src", "recursive": "true"}).recursive is True


def test_owner_chain_mismatch_remains_404(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)
    facade.list_dir.side_effect = RuntimeTargetNotFound("agent not found")

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/entries"):
        with pytest.raises(NotFound):
            unwrap(PreviewWorkspaceEntriesApi().get)(
                PreviewWorkspaceEntriesApi(), current_user=_account(), agent_id=AGENT_ID
            )


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        (InstanceInitializing("starting"), AppInstanceInitializingHTTPError),
        (InstanceMaintenance("maintenance"), AppInstanceMaintenanceHTTPError),
        (InstanceUnavailable("unavailable"), AppInstanceUnavailableHTTPError),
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
def test_workspace_faults_map_to_stable_console_errors(fault: Exception, expected: type[Exception]) -> None:
    with pytest.raises(expected):
        _translate_workspace_fault(lambda: (_ for _ in ()).throw(fault))


@pytest.mark.parametrize(
    ("resource", "method", "url", "body"),
    [
        (PreviewWorkspaceFileApi, "put", f"/agent/{AGENT_ID}/preview/workspace/file", {"path": "../x", "content": "x"}),
        (PreviewWorkspaceDirectoryApi, "post", f"/agent/{AGENT_ID}/preview/workspace/directory", {"path": "../x"}),
        (PreviewWorkspaceDirectoryApi, "delete", f"/agent/{AGENT_ID}/preview/workspace/directory?path=../x", None),
        (
            PreviewWorkspaceRenameApi,
            "post",
            f"/agent/{AGENT_ID}/preview/workspace/rename",
            {"path": "../x", "new_name": "x"},
        ),
        (
            PreviewWorkspaceMoveApi,
            "post",
            f"/agent/{AGENT_ID}/preview/workspace/move",
            {"source": "../x", "destination": "x"},
        ),
    ],
)
def test_mutation_path_validation_is_translated(
    app: Flask,
    monkeypatch: pytest.MonkeyPatch,
    resource: type,
    method: str,
    url: str,
    body: dict | None,
) -> None:
    _facade(monkeypatch)
    with app.test_request_context(url, method=method.upper(), json=body):
        instance = resource()
        with pytest.raises(WorkspaceInvalidPathHTTPError):
            unwrap(getattr(instance, method))(instance, current_user=_account(), agent_id=AGENT_ID)


def test_path_validation_is_inside_controller_fault_translation(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    facade = _facade(monkeypatch)

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/workspace/file?path=../secret"):
        with pytest.raises(WorkspaceInvalidPathHTTPError):
            unwrap(PreviewWorkspaceFileApi().get)(PreviewWorkspaceFileApi(), current_user=_account(), agent_id=AGENT_ID)

    facade.read_file.assert_not_called()

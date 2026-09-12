from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import NotFound

from controllers.common.schema import (
    query_params_from_model,
    register_response_schema_models,
    register_schema_models,
)
from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    WorkspaceDirectoryNotEmptyHTTPError,
    WorkspaceEntryExistsHTTPError,
    WorkspaceEntryNotFoundHTTPError,
    WorkspaceEntryTypeConflictHTTPError,
    WorkspaceInvalidPathHTTPError,
    WorkspaceIOConflictHTTPError,
    WorkspaceOperationTooLargeHTTPError,
    WorkspaceOperationUnsupportedHTTPError,
    WorkspaceRevisionConflictHTTPError,
)
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.application.session_runtime.contracts import (
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeTargetNotFound,
)
from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspacePath,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceEntryTypeConflict,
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
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.login import login_required
from models import Account
from services.agent_runtime_composition import build_agent_workspace_facade

WorkspaceEntryType = Literal["file", "directory", "symlink", "other"]


class WorkspaceEntriesQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = ""
    cursor: str | None = None
    limit: int = Field(default=200, ge=1, le=500)


class WorkspaceFileQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str


class WorkspaceDirectoryDeleteQuery(WorkspaceFileQuery):
    recursive: bool = False


class WorkspaceFileWritePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    content: str
    create_only: bool = Field(default=False, strict=True)
    expected_revision: str | None = None


class WorkspaceDirectoryCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    parents: bool = Field(default=False, strict=True)


class WorkspaceRenamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    new_name: str = Field(min_length=1)
    overwrite: bool = Field(default=False, strict=True)


class WorkspaceMovePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    destination: str
    overwrite: bool = Field(default=False, strict=True)


class WorkspaceEntryResponse(ResponseModel):
    path: str
    name: str
    type: WorkspaceEntryType
    size: int | None = None
    mtime: int
    revision: str


class WorkspaceEntriesResponse(ResponseModel):
    path: str
    entries: list[WorkspaceEntryResponse]
    next_cursor: str | None = None
    truncated: bool = False


class WorkspaceFileResponse(WorkspaceEntryResponse):
    binary: bool
    text: str | None = None
    truncated: bool


class WorkspaceDeleteResponse(ResponseModel):
    deleted: bool


register_schema_models(
    console_ns,
    WorkspaceFileWritePayload,
    WorkspaceDirectoryCreatePayload,
    WorkspaceRenamePayload,
    WorkspaceMovePayload,
)
register_response_schema_models(
    console_ns,
    WorkspaceEntryResponse,
    WorkspaceEntriesResponse,
    WorkspaceFileResponse,
    WorkspaceDeleteResponse,
)


def _runtime_request(account: Account, agent_id: UUID) -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=account.current_tenant_id,
            actor_type="account",
            actor_id=str(account.id),
        ),
        role=RuntimeRole.PREVIEW,
        requested_agent_id=str(agent_id),
    )


def _translate_workspace_fault(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except RuntimeTargetNotFound as error:
        raise NotFound("Agent not found") from error
    except InstanceInitializing as error:
        raise AppInstanceInitializingHTTPError() from error
    except InstanceMaintenance as error:
        raise AppInstanceMaintenanceHTTPError() from error
    except InstanceUnavailable as error:
        raise AppInstanceUnavailableHTTPError() from error
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden, WorkspaceInvalidMove) as error:
        raise WorkspaceInvalidPathHTTPError() from error
    except WorkspaceEntryNotFound as error:
        raise WorkspaceEntryNotFoundHTTPError() from error
    except WorkspaceDestinationExists as error:
        raise WorkspaceEntryExistsHTTPError() from error
    except WorkspaceDirectoryNotEmpty as error:
        raise WorkspaceDirectoryNotEmptyHTTPError() from error
    except (WorkspaceEntryTypeConflict, WorkspaceNotAFile, WorkspaceNotADirectory) as error:
        raise WorkspaceEntryTypeConflictHTTPError() from error
    except WorkspaceIOConflict as error:
        raise WorkspaceIOConflictHTTPError() from error
    except WorkspaceOperationTooLarge as error:
        raise WorkspaceOperationTooLargeHTTPError() from error
    except WorkspaceOperationUnsupported as error:
        raise WorkspaceOperationUnsupportedHTTPError() from error
    except WorkspaceRevisionConflict as error:
        raise WorkspaceRevisionConflictHTTPError() from error


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/entries")
class PreviewWorkspaceEntriesApi(Resource):
    @console_ns.doc(params=query_params_from_model(WorkspaceEntriesQuery))
    @console_ns.response(200, "Workspace entries listed", console_ns.models[WorkspaceEntriesResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        query = WorkspaceEntriesQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().list_dir(
                _runtime_request(current_user, agent_id),
                WorkspacePath.parse(query.path, allow_root=True),
                cursor=query.cursor,
                limit=query.limit,
            )
        )
        return dump_response(WorkspaceEntriesResponse, result), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/file")
class PreviewWorkspaceFileApi(Resource):
    @console_ns.doc(params=query_params_from_model(WorkspaceFileQuery))
    @console_ns.response(200, "Workspace file read", console_ns.models[WorkspaceFileResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().read_file(
                _runtime_request(current_user, agent_id), WorkspacePath.parse(query.path)
            )
        )
        return dump_response(WorkspaceFileResponse, result), 200

    @console_ns.expect(console_ns.models[WorkspaceFileWritePayload.__name__])
    @console_ns.response(200, "Workspace file written", console_ns.models[WorkspaceEntryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def put(self, current_user: Account, agent_id: UUID):
        payload = WorkspaceFileWritePayload.model_validate(console_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().write_file(
                _runtime_request(current_user, agent_id),
                WriteFileCommand(
                    path=WorkspacePath.parse(payload.path),
                    content=payload.content.encode(),
                    create_only=payload.create_only,
                    expected_revision=payload.expected_revision,
                ),
            )
        )
        return dump_response(WorkspaceEntryResponse, result), 200

    @console_ns.doc(params=query_params_from_model(WorkspaceFileQuery))
    @console_ns.response(200, "Workspace file deleted", console_ns.models[WorkspaceDeleteResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().delete_file(
                _runtime_request(current_user, agent_id), WorkspacePath.parse(query.path)
            )
        )
        return dump_response(WorkspaceDeleteResponse, result), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/directory")
class PreviewWorkspaceDirectoryApi(Resource):
    @console_ns.expect(console_ns.models[WorkspaceDirectoryCreatePayload.__name__])
    @console_ns.response(201, "Workspace directory created", console_ns.models[WorkspaceEntryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = WorkspaceDirectoryCreatePayload.model_validate(console_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().create_directory(
                _runtime_request(current_user, agent_id),
                CreateDirectoryCommand(path=WorkspacePath.parse(payload.path), parents=payload.parents),
            )
        )
        return dump_response(WorkspaceEntryResponse, result), 201

    @console_ns.doc(params=query_params_from_model(WorkspaceDirectoryDeleteQuery))
    @console_ns.response(200, "Workspace directory deleted", console_ns.models[WorkspaceDeleteResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID):
        query = WorkspaceDirectoryDeleteQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().delete_directory(
                _runtime_request(current_user, agent_id),
                DeleteDirectoryCommand(path=WorkspacePath.parse(query.path), recursive=query.recursive),
            )
        )
        return dump_response(WorkspaceDeleteResponse, result), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/rename")
class PreviewWorkspaceRenameApi(Resource):
    @console_ns.expect(console_ns.models[WorkspaceRenamePayload.__name__])
    @console_ns.response(200, "Workspace entry renamed", console_ns.models[WorkspaceEntryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = WorkspaceRenamePayload.model_validate(console_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().rename(
                _runtime_request(current_user, agent_id),
                RenameCommand(
                    source=WorkspacePath.parse(payload.path),
                    new_name=payload.new_name,
                    overwrite=payload.overwrite,
                ),
            )
        )
        return dump_response(WorkspaceEntryResponse, result), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/move")
class PreviewWorkspaceMoveApi(Resource):
    @console_ns.expect(console_ns.models[WorkspaceMovePayload.__name__])
    @console_ns.response(200, "Workspace entry moved", console_ns.models[WorkspaceEntryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = WorkspaceMovePayload.model_validate(console_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().move(
                _runtime_request(current_user, agent_id),
                MoveCommand(
                    source=WorkspacePath.parse(payload.source),
                    destination=WorkspacePath.parse(payload.destination),
                    overwrite=payload.overwrite,
                ),
            )
        )
        return dump_response(WorkspaceEntryResponse, result), 200

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from flask import request
from flask_restx import Resource
from werkzeug.exceptions import NotFound

from configs import dify_config
from controllers.common.agent_workspace_wire import (
    WORKSPACE_UPLOAD_PARAMS,
    WorkspaceCapabilitiesResponse,
    WorkspaceDeleteResponse,
    WorkspaceDirectoryCreatePayload,
    WorkspaceDirectoryDeleteQuery,
    WorkspaceEntriesQuery,
    WorkspaceEntriesResponse,
    WorkspaceEntryResponse,
    WorkspaceErrorResponse,
    WorkspaceFileQuery,
    WorkspaceFileResponse,
    WorkspaceFileWritePayload,
    WorkspaceMovePayload,
    WorkspaceRenamePayload,
    read_single_workspace_upload,
    workspace_raw_response,
)
from controllers.common.fields import BinaryFileResponse
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceConfigFaultHTTPError,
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
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.application.session_runtime.contracts import (
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceConfigFault,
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
from libs.helper import dump_response
from libs.login import login_required
from models import Account
from services.agent_runtime_composition import build_agent_workspace_facade

register_schema_models(
    console_ns,
    WorkspaceFileWritePayload,
    WorkspaceDirectoryCreatePayload,
    WorkspaceRenamePayload,
    WorkspaceMovePayload,
)
register_response_schema_models(
    console_ns,
    WorkspaceCapabilitiesResponse,
    WorkspaceEntryResponse,
    WorkspaceEntriesResponse,
    WorkspaceFileResponse,
    WorkspaceDeleteResponse,
    WorkspaceErrorResponse,
    BinaryFileResponse,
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
    except InstanceConfigFault as error:
        raise AppInstanceConfigFaultHTTPError() from error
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
    except WorkspaceFileTooLarge as error:
        raise WorkspaceFileTooLargeHTTPError() from error
    except WorkspaceOperationTooLarge as error:
        raise WorkspaceOperationTooLargeHTTPError() from error
    except WorkspaceOperationUnsupported as error:
        raise WorkspaceOperationUnsupportedHTTPError() from error
    except WorkspaceRevisionConflict as error:
        raise WorkspaceRevisionConflictHTTPError() from error


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/capabilities")
class PreviewWorkspaceCapabilitiesApi(Resource):
    @console_ns.response(200, "Workspace capabilities", console_ns.models[WorkspaceCapabilitiesResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().capabilities(
                _runtime_request(current_user, agent_id),
                file_max_bytes=dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
            )
        )
        return dump_response(WorkspaceCapabilitiesResponse, result), 200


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
        content = payload.content.encode("utf-8")
        if len(content) > dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES:
            raise WorkspaceFileTooLargeHTTPError()
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().write_file(
                _runtime_request(current_user, agent_id),
                WriteFileCommand(
                    path=WorkspacePath.parse(payload.path),
                    content=content,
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


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/raw")
class PreviewWorkspaceRawApi(Resource):
    @console_ns.doc(params=query_params_from_model(WorkspaceFileQuery), produces=["application/octet-stream"])
    @console_ns.response(200, "Workspace raw file read", console_ns.models[BinaryFileResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().read_file_raw(
                _runtime_request(current_user, agent_id),
                WorkspacePath.parse(query.path),
                if_none_match=request.headers.get("If-None-Match"),
            )
        )
        return workspace_raw_response(result)


@console_ns.route("/agent/<uuid:agent_id>/preview/workspace/upload")
class PreviewWorkspaceUploadApi(Resource):
    @console_ns.doc(consumes=["multipart/form-data"], params=WORKSPACE_UPLOAD_PARAMS)
    @console_ns.response(201, "Workspace file uploaded", console_ns.models[WorkspaceEntryResponse.__name__])
    @console_ns.response(400, "Invalid workspace upload", console_ns.models[WorkspaceErrorResponse.__name__])
    @console_ns.response(413, "Workspace file too large", console_ns.models[WorkspaceErrorResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        uploaded, parent_path = read_single_workspace_upload()
        parent = _translate_workspace_fault(lambda: WorkspacePath.parse(parent_path, allow_root=True))
        path = _translate_workspace_fault(lambda: parent.child(uploaded.filename or ""))
        max_bytes = dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES
        content = uploaded.stream.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise WorkspaceFileTooLargeHTTPError()
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().upload_file(
                _runtime_request(current_user, agent_id),
                WriteFileCommand(path=path, content=content, create_only=True),
            )
        )
        return dump_response(WorkspaceEntryResponse, result), 201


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

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from flask import request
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
from controllers.web import web_ns
from controllers.web.agent_workspace_audit import emit_published_workspace_mutation
from controllers.web.error import (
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
from controllers.web.wraps import WebApiResource
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRequest, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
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
from models import App, EndUser
from services.agent_runtime_composition import build_agent_workspace_facade

register_schema_models(
    web_ns,
    WorkspaceFileWritePayload,
    WorkspaceDirectoryCreatePayload,
    WorkspaceRenamePayload,
    WorkspaceMovePayload,
)
register_response_schema_models(
    web_ns,
    WorkspaceCapabilitiesResponse,
    WorkspaceEntryResponse,
    WorkspaceEntriesResponse,
    WorkspaceFileResponse,
    WorkspaceDeleteResponse,
    WorkspaceErrorResponse,
    BinaryFileResponse,
)


def _runtime_request(app_model: App, end_user: EndUser) -> RuntimeRequest:
    if str(app_model.tenant_id) != str(end_user.tenant_id):
        raise RuntimeTargetNotFound("web principal owner chain mismatch")
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=str(app_model.tenant_id),
            actor_type="end_user",
            actor_id=str(end_user.id),
            authenticated_app_id=str(app_model.id),
        ),
        role=RuntimeRole.PUBLISHED,
    )


def _translate_workspace_fault(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except (RuntimeTargetNotFound, AgentNotPublished) as error:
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


@web_ns.route("/agent/workspace/capabilities")
class PublishedWorkspaceCapabilitiesApi(WebApiResource):
    @web_ns.response(200, "Workspace capabilities", web_ns.models[WorkspaceCapabilitiesResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().capabilities(
                _runtime_request(app_model, end_user),
                file_max_bytes=dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
            )
        )
        return dump_response(WorkspaceCapabilitiesResponse, result), 200


@web_ns.route("/agent/workspace/entries")
class PublishedWorkspaceEntriesApi(WebApiResource):
    @web_ns.doc(params=query_params_from_model(WorkspaceEntriesQuery))
    @web_ns.response(200, "Workspace entries listed", web_ns.models[WorkspaceEntriesResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        query = WorkspaceEntriesQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().list_dir(
                _runtime_request(app_model, end_user),
                WorkspacePath.parse(query.path, allow_root=True),
                cursor=query.cursor,
                limit=query.limit,
            )
        )
        return dump_response(WorkspaceEntriesResponse, result), 200


@web_ns.route("/agent/workspace/file")
class PublishedWorkspaceFileApi(WebApiResource):
    @web_ns.doc(params=query_params_from_model(WorkspaceFileQuery))
    @web_ns.response(200, "Workspace file read", web_ns.models[WorkspaceFileResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().read_file(
                _runtime_request(app_model, end_user), WorkspacePath.parse(query.path)
            )
        )
        return dump_response(WorkspaceFileResponse, result), 200

    @web_ns.expect(web_ns.models[WorkspaceFileWritePayload.__name__])
    @web_ns.response(200, "Workspace file written", web_ns.models[WorkspaceEntryResponse.__name__])
    def put(self, app_model: App, end_user: EndUser):
        payload = WorkspaceFileWritePayload.model_validate(web_ns.payload or {})
        content = payload.content.encode("utf-8")
        if len(content) > dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES:
            raise WorkspaceFileTooLargeHTTPError()
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().write_file(
                _runtime_request(app_model, end_user),
                WriteFileCommand(
                    path=WorkspacePath.parse(payload.path),
                    content=content,
                    create_only=payload.create_only,
                    expected_revision=payload.expected_revision,
                ),
            )
        )
        emit_published_workspace_mutation(
            app=app_model,
            end_user=end_user,
            operation="file.write",
            path=payload.path,
            create_only=payload.create_only,
        )
        return dump_response(WorkspaceEntryResponse, result), 200

    @web_ns.doc(params=query_params_from_model(WorkspaceFileQuery))
    @web_ns.response(200, "Workspace file deleted", web_ns.models[WorkspaceDeleteResponse.__name__])
    def delete(self, app_model: App, end_user: EndUser):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().delete_file(
                _runtime_request(app_model, end_user), WorkspacePath.parse(query.path)
            )
        )
        emit_published_workspace_mutation(app=app_model, end_user=end_user, operation="file.delete", path=query.path)
        return dump_response(WorkspaceDeleteResponse, result), 200


@web_ns.route("/agent/workspace/raw")
class PublishedWorkspaceRawApi(WebApiResource):
    @web_ns.doc(params=query_params_from_model(WorkspaceFileQuery), produces=["application/octet-stream"])
    @web_ns.response(200, "Workspace raw file read", web_ns.models[BinaryFileResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        query = WorkspaceFileQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().read_file_raw(
                _runtime_request(app_model, end_user),
                WorkspacePath.parse(query.path),
                if_none_match=request.headers.get("If-None-Match"),
            )
        )
        return workspace_raw_response(result)


@web_ns.route("/agent/workspace/upload")
class PublishedWorkspaceUploadApi(WebApiResource):
    @web_ns.doc(consumes=["multipart/form-data"], params=WORKSPACE_UPLOAD_PARAMS)
    @web_ns.response(201, "Workspace file uploaded", web_ns.models[WorkspaceEntryResponse.__name__])
    @web_ns.response(400, "Invalid workspace upload", web_ns.models[WorkspaceErrorResponse.__name__])
    @web_ns.response(413, "Workspace file too large", web_ns.models[WorkspaceErrorResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        uploaded, parent_path = read_single_workspace_upload()
        parent = _translate_workspace_fault(lambda: WorkspacePath.parse(parent_path, allow_root=True))
        path = _translate_workspace_fault(lambda: parent.child(uploaded.filename or ""))
        max_bytes = dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES
        content = uploaded.stream.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise WorkspaceFileTooLargeHTTPError()
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().upload_file(
                _runtime_request(app_model, end_user),
                WriteFileCommand(path=path, content=content, create_only=True),
            )
        )
        emit_published_workspace_mutation(
            app=app_model,
            end_user=end_user,
            operation="file.upload",
            path=path.value,
        )
        return dump_response(WorkspaceEntryResponse, result), 201


@web_ns.route("/agent/workspace/directory")
class PublishedWorkspaceDirectoryApi(WebApiResource):
    @web_ns.expect(web_ns.models[WorkspaceDirectoryCreatePayload.__name__])
    @web_ns.response(201, "Workspace directory created", web_ns.models[WorkspaceEntryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        payload = WorkspaceDirectoryCreatePayload.model_validate(web_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().create_directory(
                _runtime_request(app_model, end_user),
                CreateDirectoryCommand(path=WorkspacePath.parse(payload.path), parents=payload.parents),
            )
        )
        emit_published_workspace_mutation(
            app=app_model, end_user=end_user, operation="directory.create", path=payload.path
        )
        return dump_response(WorkspaceEntryResponse, result), 201

    @web_ns.doc(params=query_params_from_model(WorkspaceDirectoryDeleteQuery))
    @web_ns.response(200, "Workspace directory deleted", web_ns.models[WorkspaceDeleteResponse.__name__])
    def delete(self, app_model: App, end_user: EndUser):
        query = WorkspaceDirectoryDeleteQuery.model_validate(request.args.to_dict(flat=True))
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().delete_directory(
                _runtime_request(app_model, end_user),
                DeleteDirectoryCommand(path=WorkspacePath.parse(query.path), recursive=query.recursive),
            )
        )
        emit_published_workspace_mutation(
            app=app_model,
            end_user=end_user,
            operation="directory.delete",
            path=query.path,
            recursive=query.recursive,
        )
        return dump_response(WorkspaceDeleteResponse, result), 200


@web_ns.route("/agent/workspace/rename")
class PublishedWorkspaceRenameApi(WebApiResource):
    @web_ns.expect(web_ns.models[WorkspaceRenamePayload.__name__])
    @web_ns.response(200, "Workspace entry renamed", web_ns.models[WorkspaceEntryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        payload = WorkspaceRenamePayload.model_validate(web_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().rename(
                _runtime_request(app_model, end_user),
                RenameCommand(
                    source=WorkspacePath.parse(payload.path),
                    new_name=payload.new_name,
                    overwrite=payload.overwrite,
                ),
            )
        )
        emit_published_workspace_mutation(
            app=app_model,
            end_user=end_user,
            operation="entry.rename",
            path=payload.path,
            destination=payload.new_name,
            overwrite=payload.overwrite,
        )
        return dump_response(WorkspaceEntryResponse, result), 200


@web_ns.route("/agent/workspace/move")
class PublishedWorkspaceMoveApi(WebApiResource):
    @web_ns.expect(web_ns.models[WorkspaceMovePayload.__name__])
    @web_ns.response(200, "Workspace entry moved", web_ns.models[WorkspaceEntryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        payload = WorkspaceMovePayload.model_validate(web_ns.payload or {})
        result = _translate_workspace_fault(
            lambda: build_agent_workspace_facade().move(
                _runtime_request(app_model, end_user),
                MoveCommand(
                    source=WorkspacePath.parse(payload.source),
                    destination=WorkspacePath.parse(payload.destination),
                    overwrite=payload.overwrite,
                ),
            )
        )
        emit_published_workspace_mutation(
            app=app_model,
            end_user=end_user,
            operation="entry.move",
            path=payload.source,
            destination=payload.destination,
            overwrite=payload.overwrite,
        )
        return dump_response(WorkspaceEntryResponse, result), 200

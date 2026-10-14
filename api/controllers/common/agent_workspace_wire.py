from typing import Literal

from flask import Response
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.datastructures import FileStorage

from controllers.common.errors import InvalidArgumentError, NoFileUploadedError, TooManyFilesError
from core.agent_sdk.application.workspace.contracts import WorkspaceRawFile
from fields.base import ResponseModel

WorkspaceEntryType = Literal["file", "directory", "symlink", "other"]

WORKSPACE_UPLOAD_PARAMS = {
    "file": {
        "description": (
            "Exactly one file. Any media type is accepted. "
            "Maximum size is deployment-configured (AGENT_WORKSPACE_FILE_MAX_BYTES)."
        ),
        "in": "formData",
        "type": "file",
        "required": True,
    },
    "parent_path": {
        "description": "Workspace directory receiving the file; empty means workspace root",
        "in": "formData",
        "type": "string",
        "required": True,
    },
}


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
    media_type: str
    editable: bool
    truncated: bool


class WorkspaceDeleteResponse(ResponseModel):
    deleted: bool


class WorkspaceCapabilitiesResponse(ResponseModel):
    file_max_bytes: int = Field(gt=0)


class WorkspaceErrorResponse(ResponseModel):
    code: str
    message: str
    status: int


def read_single_workspace_upload() -> tuple[FileStorage, str]:
    """Return the one uploaded file and its parent path.

    Any media type is accepted. Missing, unnamed, and extra files are rejected
    with the shared file-upload errors. A missing parent_path is ``invalid_param``.
    """
    from flask import request

    uploaded_files = list(request.files.items(multi=True))
    if not uploaded_files or not uploaded_files[0][1].filename:
        raise NoFileUploadedError()
    if len(uploaded_files) != 1 or uploaded_files[0][0] != "file":
        raise TooManyFilesError()
    if "parent_path" not in request.form:
        raise InvalidArgumentError("parent_path is required")
    return uploaded_files[0][1], request.form["parent_path"]


def workspace_raw_response(file: WorkspaceRawFile) -> Response:
    status = 304 if file.not_modified else 200
    response = Response(file.content or b"", status=status, content_type=file.media_type)
    response.headers["ETag"] = f'"{file.revision}"'
    response.headers["Cache-Control"] = "private, no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if file.content_disposition:
        response.headers["Content-Disposition"] = file.content_disposition
    return response

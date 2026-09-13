from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from fields.base import ResponseModel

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

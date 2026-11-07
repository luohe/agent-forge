from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, Field, WithJsonSchema

# --- Workflow schemas ---

WORKFLOW_INPUT_FILE_ITEM_SCHEMA: dict[str, object] = {
    "type": "object",
    "required": ["type", "transfer_method"],
    "properties": {
        "type": {
            "description": "File type.",
            "enum": ["document", "image", "audio", "video", "custom"],
            "type": "string",
        },
        "transfer_method": {
            "description": "Transfer method: `remote_url` for file URL, `local_file` for uploaded file.",
            "enum": ["remote_url", "local_file"],
            "type": "string",
        },
        "url": {
            "description": "File URL when `transfer_method` is `remote_url`.",
            "format": "url",
            "type": "string",
        },
        "upload_file_id": {
            "description": (
                "Uploaded file ID obtained from the [Upload File](/api-reference/files/upload-file) API when "
                "`transfer_method` is `local_file`."
            ),
            "type": "string",
        },
    },
}
WORKFLOW_INPUT_FILE_LIST_SCHEMA: dict[str, object] = {
    "anyOf": [{"items": WORKFLOW_INPUT_FILE_ITEM_SCHEMA, "type": "array"}, {"type": "null"}]
}
WorkflowInputFileList = Annotated[list[dict[str, Any]] | None, WithJsonSchema(WORKFLOW_INPUT_FILE_LIST_SCHEMA)]


class DefaultBlockConfigQuery(BaseModel):
    q: str | None = None


class WorkflowListQuery(BaseModel):
    page: int = Field(default=1, ge=1, le=99999)
    limit: int = Field(default=10, ge=1, le=100)
    user_id: str | None = None
    named_only: bool = False


class WorkflowRunPayload(BaseModel):
    inputs: dict[str, Any] = Field(
        description=(
            "Key-value pairs for workflow input variables. Values for file-type variables should be arrays of "
            "file objects with `type`, `transfer_method`, and either `url` or `upload_file_id`. Refer to the "
            "`user_input_form` field in the [Get App Parameters](/api-reference/applications/get-app-parameters) "
            "response to discover the variable names and types expected by your app."
        )
    )
    files: WorkflowInputFileList = Field(
        default=None,
        description=(
            "File list for workflow system file inputs. Available when file upload is enabled for the workflow. "
            "To attach a local file, first upload it via [Upload File](/api-reference/files/upload-file) and use "
            "the returned `id` as `upload_file_id` with `transfer_method: local_file`."
        ),
    )


class WorkflowUpdatePayload(BaseModel):
    marked_name: str | None = Field(default=None, max_length=20)
    marked_comment: str | None = Field(default=None, max_length=100)


# --- Dataset schemas ---


DOCUMENT_BATCH_DOWNLOAD_ZIP_MAX_DOCS = 100


class ChildChunkCreatePayload(BaseModel):
    content: str = Field(description="Child chunk text content.")


class ChildChunkUpdatePayload(BaseModel):
    content: str = Field(description="Child chunk text content.")


class DocumentBatchDownloadZipPayload(BaseModel):
    """Request payload for bulk downloading documents as a zip archive."""

    document_ids: list[UUID] = Field(
        ...,
        min_length=1,
        max_length=DOCUMENT_BATCH_DOWNLOAD_ZIP_MAX_DOCS,
        description="List of document IDs to include in the ZIP download.",
    )


class MetadataUpdatePayload(BaseModel):
    name: str = Field(description="New metadata field name.")

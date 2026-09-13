from __future__ import annotations

import httpx
import pytest

from core.agent_sdk.adapters.node_workspace_gateway import NodeWorkspaceGateway
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import InstanceInitializing, InstanceUnavailable
from core.agent_sdk.application.workspace.contracts import WorkspacePath, WriteFileCommand
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceEntryNotFound,
    WorkspaceRevisionConflict,
)


class FakeClient:
    def __init__(self) -> None:
        self.calls = []
        self.error = None

    def list_workspace_entries(self, key, path, **identity):
        if self.error:
            raise self.error
        self.calls.append(("list", key, path, identity))
        return {"path": path, "entries": []}

    def read_workspace_file_raw(self, key, path, **options):
        self.calls.append(("raw", key, path, options))
        request = httpx.Request("GET", "http://node/workspace/raw")
        return httpx.Response(
            200,
            request=request,
            content=b"\x00raw",
            headers={"Content-Type": "application/octet-stream", "ETag": '"rev-1"'},
        )

    def write_workspace_file(self, key, path, content, **options):
        self.calls.append(("write", key, path, content, options))
        return {"path": path}

    def upload_workspace_file(self, key, path, filename, content, **options):
        self.calls.append(("upload", key, path, filename, content, options))
        return {"path": path}


def _key() -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)


def _http_error(code: str, status: int = 409) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://node/workspace")
    response = httpx.Response(status, request=request, json={"code": code})
    return httpx.HTTPStatusError("error", request=request, response=response)


def test_gateway_forwards_runtime_fence() -> None:
    client = FakeClient()
    gateway = NodeWorkspaceGateway(client)

    assert gateway.list_dir(_key(), "src", instance_id="instance-1", generation=4) == {
        "path": "src",
        "entries": [],
    }
    assert client.calls == [
        (
            "list",
            _key(),
            "src",
            {"instance_id": "instance-1", "generation": 4, "cursor": None, "limit": 200},
        )
    ]


def test_gateway_preserves_raw_bytes_and_headers() -> None:
    client = FakeClient()
    gateway = NodeWorkspaceGateway(client)

    result = gateway.read_file_raw(_key(), "asset.bin", instance_id="instance-1", generation=4, if_none_match='"old"')

    assert result.content == b"\x00raw"
    assert result.media_type == "application/octet-stream"
    assert result.revision == "rev-1"
    assert result.not_modified is False
    assert client.calls[0][3]["if_none_match"] == '"old"'


def test_gateway_uploads_bytes_with_runtime_fence() -> None:
    client = FakeClient()
    gateway = NodeWorkspaceGateway(client)
    command = WriteFileCommand(path=WorkspacePath.parse("assets/image.png"), content=b"png", create_only=True)

    gateway.upload_file(_key(), command, instance_id="instance-1", generation=4)

    assert client.calls == [
        ("upload", _key(), "assets/image.png", "image.png", b"png", {"instance_id": "instance-1", "generation": 4})
    ]


def test_gateway_decodes_write_content() -> None:
    client = FakeClient()
    gateway = NodeWorkspaceGateway(client)
    command = WriteFileCommand(path=WorkspacePath.parse("note.txt"), content="你好".encode(), expected_revision="rev-1")

    gateway.write_file(_key(), command, instance_id="instance-1", generation=4)

    assert client.calls[0][3] == "你好"
    assert client.calls[0][4]["expected_revision"] == "rev-1"


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("workspace_entry_not_found", WorkspaceEntryNotFound),
        ("workspace_entry_exists", WorkspaceDestinationExists),
        ("workspace_revision_conflict", WorkspaceRevisionConflict),
        ("stale_runtime_instance", InstanceInitializing),
    ],
)
def test_gateway_maps_node_errors(code: str, expected: type[Exception]) -> None:
    client = FakeClient()
    client.error = _http_error(code)
    gateway = NodeWorkspaceGateway(client)

    with pytest.raises(expected):
        gateway.list_dir(_key(), "src", instance_id="instance-1", generation=4)


def test_gateway_maps_network_failure() -> None:
    client = FakeClient()
    client.error = httpx.ConnectError("offline")
    gateway = NodeWorkspaceGateway(client)

    with pytest.raises(InstanceUnavailable):
        gateway.list_dir(_key(), "src", instance_id="instance-1", generation=4)

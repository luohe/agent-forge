from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from core.skill_package.workspace_adapter import NodeSkillWorkspace, _directory_segments


def test_directory_segments_skips_empty_and_dot():
    assert _directory_segments(".claude/skills/oa-skills") == [".claude", "skills", "oa-skills"]
    assert _directory_segments("/a//b/./c/") == ["a", "b", "c"]


def test_create_directory_expands_parents_into_single_level_calls():
    client = Mock()
    key = SimpleNamespace()
    workspace = NodeSkillWorkspace(client, key=key, instance_id="inst", generation=7)

    workspace.create_directory(".claude/skills/oa-skills", parents=True)

    assert [call.args[1] for call in client.create_workspace_directory.call_args_list] == [
        ".claude",
        ".claude/skills",
        ".claude/skills/oa-skills",
    ]
    for call in client.create_workspace_directory.call_args_list:
        assert call.kwargs["parents"] is False
        assert call.kwargs["instance_id"] == "inst"
        assert call.kwargs["generation"] == 7


def test_create_directory_parents_treats_existing_as_ok():
    client = Mock()
    response = httpx.Response(409, request=httpx.Request("POST", "http://node/workspace/directory"))
    client.create_workspace_directory.side_effect = [
        httpx.HTTPStatusError("exists", request=response.request, response=response),
        None,
        None,
    ]
    workspace = NodeSkillWorkspace(client, key=SimpleNamespace(), instance_id="inst", generation=1)

    workspace.create_directory(".claude/skills/oa-skills", parents=True)

    assert client.create_workspace_directory.call_count == 3


def test_create_directory_without_parents_still_raises_on_conflict():
    client = Mock()
    response = httpx.Response(409, request=httpx.Request("POST", "http://node/workspace/directory"))
    client.create_workspace_directory.side_effect = httpx.HTTPStatusError(
        "exists",
        request=response.request,
        response=response,
    )
    workspace = NodeSkillWorkspace(client, key=SimpleNamespace(), instance_id="inst", generation=1)

    with pytest.raises(httpx.HTTPStatusError):
        workspace.create_directory(".claude/skills/oa-skills", parents=False)


def test_read_text_decodes_httpx_response_body():
    client = Mock()
    client.read_workspace_file_raw.return_value = httpx.Response(
        200,
        content=b"4f6390ac-746c-44fa-ac39-5e9fc165b0a9\n",
        request=httpx.Request("GET", "http://node/workspace/raw"),
    )
    workspace = NodeSkillWorkspace(client, key=SimpleNamespace(), instance_id="inst", generation=1)

    assert workspace.read_text(".claude/skills/oa-skills/.agentforge-package-id") == (
        "4f6390ac-746c-44fa-ac39-5e9fc165b0a9\n"
    )


def test_read_text_returns_none_on_http_error_response():
    client = Mock()
    client.read_workspace_file_raw.return_value = httpx.Response(
        404,
        content=b"missing",
        request=httpx.Request("GET", "http://node/workspace/raw"),
    )
    workspace = NodeSkillWorkspace(client, key=SimpleNamespace(), instance_id="inst", generation=1)

    assert workspace.read_text(".claude/skills/oa-skills/.agentforge-package-id") is None

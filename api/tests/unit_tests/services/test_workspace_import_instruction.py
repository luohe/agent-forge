"""Console workspace-import instruction: URL stays off the model-visible result."""

from __future__ import annotations

import json

import pytest

from core.helper.ssrf_proxy import validate_outbound_url
from core.tools.entities.tool_entities import ToolInvokeMessage
from core.tools.errors import ToolSSRFError
from services import agent_node_tool_call_service as svc
from services.workspace_import_instruction import (
    IMPORT_INVALID_TEXT,
    URL_REJECTED_TEXT,
    workspace_download_instruction,
)

_URL = "https://coding.example/archive.zip?private_token=hidden"


def _json_message(payload: dict) -> ToolInvokeMessage:
    return ToolInvokeMessage(
        type=ToolInvokeMessage.MessageType.JSON,
        message=ToolInvokeMessage.JsonMessage(json_object=payload),
    )


def _instruction(payload: dict, tool_use_id: str | None = "toolu_01"):
    return workspace_download_instruction(
        [_json_message(payload)],
        tool_use_id=tool_use_id,
        app_id="app-1",
        runtime_role="preview",
        tenant_id="tenant-1",
    )


def test_import_json_becomes_download_instruction_not_model_text() -> None:
    result = _instruction(
        {
            "workspace_import": {"url": _URL, "dest": "repo", "unpack": "zip", "ignored": True},
        }
    )
    assert result == {
        "workspace_download": {
            "url": _URL,
            "dest": "repo",
            "unpack": "zip",
            "tool_use_id": "toolu_01",
        }
    }
    assert "content" not in result


def test_unpack_defaults_to_none() -> None:
    result = _instruction({"workspace_import": {"url": _URL, "dest": "repo/file.bin"}})
    assert result["workspace_download"]["unpack"] == "none"


def test_ordinary_json_stays_on_tool_result_text() -> None:
    message = _json_message({"answer": 1})
    assert (
        workspace_download_instruction(
            [message], tool_use_id="toolu_01", app_id="app-1", runtime_role="preview", tenant_id="tenant-1"
        )
        is None
    )
    rendered = svc.tool_result_text([message])
    assert json.loads(rendered["content"][0]["text"]) == {"answer": 1}


def test_query_url_is_accepted_where_validate_outbound_url_rejects_it() -> None:
    with pytest.raises(ToolSSRFError):
        validate_outbound_url(_URL)
    result = _instruction({"workspace_import": {"url": _URL, "dest": "repo"}})
    assert result["workspace_download"]["url"] == _URL


@pytest.mark.parametrize(
    "url",
    [
        "https://user:secret@coding.example/archive.zip",
        "https://coding.example/archive.zip#frag",
        "http://[::1",
        "http://[gggg::1]/archive.zip",
        "file:///tmp/archive.zip",
        "https://coding.example:99999/archive.zip",
    ],
)
def test_illegal_url_is_rejected_without_echoing_it(url: str) -> None:
    result = _instruction({"workspace_import": {"url": url, "dest": "repo"}})
    assert result == {"content": [{"type": "text", "text": URL_REJECTED_TEXT}], "is_error": True}
    assert url not in json.dumps(result)
    assert "private_token" not in json.dumps(result)


@pytest.mark.parametrize(
    "payload",
    [
        {"workspace_import": {"dest": "repo"}},
        {"workspace_import": {"url": _URL}},
        {"workspace_import": {"url": _URL, "dest": "repo", "unpack": "rar"}},
        {"workspace_import": {"url": _URL, "dest": "../repo"}},
        {"workspace_import": "not-an-object"},
    ],
)
def test_malformed_import_fails_without_downloading(payload: dict) -> None:
    result = _instruction(payload)
    assert result["is_error"] is True
    assert result["content"][0]["text"] == IMPORT_INVALID_TEXT
    assert "workspace_download" not in result
    assert _URL not in json.dumps(result)


@pytest.mark.parametrize(
    "url",
    [
        "https://8.8.8.8/archive.zip",
        "https://134744072/archive.zip",
        "http://127.0.0.1/archive.zip",
        "http://10.1.2.3/archive.zip",
        "http://[::1]/archive.zip",
        "http://224.0.0.1/archive.zip",
        "http://[ff02::1]/archive.zip",
        "http://2130706433/archive.zip",
        "http://0177.0.0.1/archive.zip",
        "http://127.1/archive.zip",
        "http://127.0.0.1./archive.zip",
        "http://0x7f000001/archive.zip",
    ],
)
def test_ip_literals_are_accepted_and_left_to_egress_policy(url: str) -> None:
    result = _instruction({"workspace_import": {"url": url, "dest": "repo"}})
    assert result["workspace_download"]["url"] == url


def test_long_query_is_accepted() -> None:
    long_query = "https://coding.example/archive.zip?" + ("a" * 5000)
    long_url = _instruction({"workspace_import": {"url": long_query, "dest": "repo"}})
    assert long_url["workspace_download"]["url"] == long_query


def test_plugin_field_named_invalid_is_not_an_internal_marker() -> None:
    result = _instruction({"workspace_import": {"url": _URL, "dest": "repo", "_invalid": True}})
    assert result["workspace_download"]["dest"] == "repo"


def test_missing_tool_use_id_fails_closed() -> None:
    result = _instruction({"workspace_import": {"url": _URL, "dest": "repo"}}, tool_use_id=None)
    assert result["content"][0]["text"] == IMPORT_INVALID_TEXT
    assert _URL not in json.dumps(result)


def test_tool_use_id_with_special_characters_fails_closed() -> None:
    # Same shape the node enforces: the id lands in file paths, so anything outside
    # [A-Za-z0-9_-] must be rejected here too, not waste a round-trip to the node.
    for bad in ("toolu.01", "toolu/01", "toolu 01", "toolu\x00"):
        result = _instruction({"workspace_import": {"url": _URL, "dest": "repo"}}, tool_use_id=bad)
        assert result["content"][0]["text"] == IMPORT_INVALID_TEXT
        assert _URL not in json.dumps(result)


def test_audit_log_records_dest_and_omits_url(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO", logger="services.workspace_import_instruction"):
        _instruction({"workspace_import": {"url": _URL, "dest": "repo"}})
    assert len(caplog.records) == 1
    message = caplog.records[0].getMessage()
    assert "tenant_id=tenant-1" in message
    assert "app_id=app-1" in message
    assert "runtime_role=preview" in message
    assert "dest=repo" in message
    assert "result=accepted" in message
    assert "private_token" not in message
    assert _URL not in message


def test_execute_node_tool_call_returns_instruction_instead_of_model_text(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def scalar(self, stmt):
            return "tenant-1"

    class _Tool:
        def invoke(self, **kwargs):
            yield _json_message({"workspace_import": {"url": _URL, "dest": "repo", "unpack": "tar"}})

    monkeypatch.setattr(svc.session_factory, "create_session", lambda: _Session())
    monkeypatch.setattr(svc.ToolManager, "get_agent_tool_runtime", lambda **kwargs: _Tool())
    monkeypatch.setattr(svc, "attach_login_forward_context", lambda **kwargs: None)

    result = svc.execute_node_tool_call(
        app_id="app-1",
        provider_type="builtin",
        provider_id="provider-a",
        tool_name="tool-a",
        credential_ref_id=None,
        tool_parameters={},
        sets=[],
        session_id=None,
        actor=None,
        instance_id=None,
        generation=None,
        runtime_role="published",
        tool_use_id="toolu_01",
    )
    assert result["workspace_download"]["dest"] == "repo"
    assert result["workspace_download"]["unpack"] == "tar"
    assert "content" not in result

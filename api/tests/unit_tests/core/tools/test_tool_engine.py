from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest

from core.app.entities.app_invoke_entities import InvokeFrom
from core.tools.__base.tool import Tool
from core.tools.__base.tool_runtime import ToolRuntime
from core.tools.entities.common_entities import I18nObject
from core.tools.entities.tool_entities import (
    ToolEntity,
    ToolIdentity,
    ToolInvokeMessage,
    ToolInvokeMessageBinary,
    ToolInvokeMeta,
    ToolProviderType,
)
from core.tools.tool_engine import ToolEngine


class _DummyTool(Tool):
    result: Any
    raise_error: Exception | None

    def __init__(self, entity: ToolEntity, runtime: ToolRuntime):
        super().__init__(entity=entity, runtime=runtime)
        self.result = [self.create_text_message("ok")]
        self.raise_error = None

    def tool_provider_type(self) -> ToolProviderType:
        return ToolProviderType.BUILT_IN

    def _invoke(
        self,
        session: Any,
        user_id: str,
        tool_parameters: dict[str, Any],
        conversation_id: str | None = None,
        app_id: str | None = None,
        message_id: str | None = None,
    ) -> Generator[ToolInvokeMessage, None, None]:
        if self.raise_error:
            raise self.raise_error
        if isinstance(self.result, list | Generator):
            yield from self.result
        else:
            yield self.result


def _build_tool() -> _DummyTool:
    entity = ToolEntity(
        identity=ToolIdentity(author="author", name="tool-a", label=I18nObject(en_US="tool-a"), provider="provider-a"),
        parameters=[],
    )
    runtime = ToolRuntime(tenant_id="tenant-1", invoke_from=InvokeFrom.DEBUGGER, runtime_parameters={"rt": 1})
    return _DummyTool(entity=entity, runtime=runtime)


def test_convert_tool_response_to_str_and_extract_binary_messages():
    tool = _build_tool()
    messages = [
        tool.create_text_message("hello"),
        tool.create_link_message("https://example.com"),
        ToolInvokeMessage(
            type=ToolInvokeMessage.MessageType.IMAGE,
            message=ToolInvokeMessage.TextMessage(text="https://example.com/a.png"),
            meta={"mime_type": "image/png"},
        ),
        tool.create_json_message({"a": 1}),
        tool.create_json_message({"a": 1}, suppress_output=True),
    ]
    text = ToolEngine.tool_response_to_str(messages)
    assert "hello" in text
    assert "result link: https://example.com." in text
    assert '"a": 1' in text

    blob_message = ToolInvokeMessage(
        type=ToolInvokeMessage.MessageType.BLOB,
        message=ToolInvokeMessage.TextMessage(text="https://example.com/blob.bin"),
        meta={"mime_type": "application/octet-stream"},
    )
    link_message = ToolInvokeMessage(
        type=ToolInvokeMessage.MessageType.LINK,
        message=ToolInvokeMessage.TextMessage(text="https://example.com/file.pdf"),
        meta={"mime_type": "application/pdf"},
    )
    binaries = list(ToolEngine._extract_tool_response_binary_and_text([messages[2], blob_message, link_message]))
    assert [b.mimetype for b in binaries] == ["image/png", "application/octet-stream", "application/pdf"]

    with pytest.raises(ValueError, match="missing meta data"):
        list(
            ToolEngine._extract_tool_response_binary_and_text(
                [
                    ToolInvokeMessage(
                        type=ToolInvokeMessage.MessageType.IMAGE,
                        message=ToolInvokeMessage.TextMessage(text="x"),
                    )
                ]
            )
        )


def test_invoke_yields_messages_and_meta():
    tool = _build_tool()
    invoked = list(ToolEngine._invoke(MagicMock(), tool, {"a": 1}, user_id="u"))
    assert invoked[0].type == ToolInvokeMessage.MessageType.TEXT
    assert isinstance(invoked[-1], ToolInvokeMeta)
    assert invoked[-1].error is None


def test_generic_invoke_success_and_error_paths():
    tool = _build_tool()
    callback = Mock()
    callback.on_tool_execution.side_effect = lambda **kwargs: kwargs["tool_outputs"]
    response = list(
        ToolEngine.generic_invoke(
            session=MagicMock(),
            tool=tool,
            tool_parameters={"x": 1},
            user_id="u1",
            workflow_tool_callback=callback,
            workflow_call_depth=0,
            conversation_id="c1",
            app_id="a1",
            message_id="m1",
        )
    )
    assert response[0].message.text == "ok"
    callback.on_tool_start.assert_called_once()
    callback.on_tool_execution.assert_called_once()

    tool.raise_error = RuntimeError("boom")
    error_callback = Mock()
    error_callback.on_tool_execution.side_effect = lambda **kwargs: list(kwargs["tool_outputs"])
    with pytest.raises(RuntimeError, match="boom"):
        list(
            ToolEngine.generic_invoke(
                session=MagicMock(),
                tool=tool,
                tool_parameters={"x": 1},
                user_id="u1",
                workflow_tool_callback=error_callback,
                workflow_call_depth=0,
            )
        )
    error_callback.on_tool_error.assert_called_once()


def test_convert_tool_response_excludes_variable_messages():
    """Regression test for issue #34723.

    WorkflowTool._invoke yields VARIABLE, TEXT, and suppressed-JSON messages.
    tool_response_to_str must skip VARIABLE messages so that the
    returned string contains only the TEXT representation and not a
    duplicated, garbled Pydantic repr of the same data.
    """
    tool = _build_tool()
    outputs = {"reports": "hello"}
    messages = [
        tool.create_variable_message(variable_name="reports", variable_value="hello"),
        tool.create_text_message('{"reports": "hello"}'),
        tool.create_json_message(outputs, suppress_output=True),
    ]

    result = ToolEngine.tool_response_to_str(messages)

    assert result == '{"reports": "hello"}'
    assert "variable_name" not in result

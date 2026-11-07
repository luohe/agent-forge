import contextlib
import json
import logging
from collections.abc import Generator, Iterable
from copy import deepcopy
from datetime import UTC, datetime
from mimetypes import guess_type
from typing import Any, Union, cast

from sqlalchemy.orm import Session, sessionmaker
from yarl import URL

from core.app.entities.app_invoke_entities import InvokeFrom
from core.callback_handler.workflow_tool_callback_handler import DifyWorkflowCallbackHandler
from core.tools.__base.tool import Tool
from core.tools.entities.tool_entities import (
    ToolInvokeMessage,
    ToolInvokeMessageBinary,
    ToolInvokeMeta,
    ToolParameter,
)
from core.tools.errors import (
    ToolEngineInvokeError,
    ToolInvokeError,
    ToolNotFoundError,
    ToolNotSupportedError,
    ToolParameterValidationError,
    ToolProviderCredentialValidationError,
    ToolProviderNotFoundError,
)
from core.tools.utils.message_transformer import ToolFileMessageTransformer, safe_json_value
from extensions.ext_database import db
from graphon.file import FileTransferMethod, FileType
from models.enums import CreatorUserRole, MessageFileBelongsTo
from models.model import Message, MessageFile

logger = logging.getLogger(__name__)


class ToolEngine:
    """
    Tool runtime engine take care of the tool executions.
    """

    @staticmethod
    def generic_invoke(
        session: Session,
        tool: Tool,
        tool_parameters: dict[str, Any],
        user_id: str,
        workflow_tool_callback: DifyWorkflowCallbackHandler,
        workflow_call_depth: int,
        conversation_id: str | None = None,
        app_id: str | None = None,
        message_id: str | None = None,
    ) -> Generator[ToolInvokeMessage, None, None]:
        """
        Workflow invokes the tool with the given arguments.
        """
        try:
            # hit the callback handler
            workflow_tool_callback.on_tool_start(tool_name=tool.entity.identity.name, tool_inputs=tool_parameters)

            # WorkflowTool depth tracking removed (workflow engine removed)
            if hasattr(tool, "workflow_call_depth"):
                tool.workflow_call_depth = workflow_call_depth + 1

            if tool.runtime and tool.runtime.runtime_parameters:
                tool_parameters = {**tool.runtime.runtime_parameters, **tool_parameters}

            response = tool.invoke(
                session=session,
                user_id=user_id,
                tool_parameters=tool_parameters,
                conversation_id=conversation_id,
                app_id=app_id,
                message_id=message_id,
            )

            # hit the callback handler
            response = workflow_tool_callback.on_tool_execution(
                tool_name=tool.entity.identity.name,
                tool_inputs=tool_parameters,
                tool_outputs=response,
            )

            return response
        except Exception as e:
            workflow_tool_callback.on_tool_error(e)
            raise e

    @staticmethod
    def _invoke(
        session: Session,
        tool: Tool,
        tool_parameters: dict[str, Any],
        user_id: str,
        conversation_id: str | None = None,
        app_id: str | None = None,
        message_id: str | None = None,
    ) -> Generator[ToolInvokeMessage | ToolInvokeMeta, None, None]:
        """
        Invoke the tool with the given arguments.
        """
        started_at = datetime.now(UTC)
        meta = ToolInvokeMeta(
            time_cost=0.0,
            error=None,
            tool_config={
                "tool_name": tool.entity.identity.name,
                "tool_provider": tool.entity.identity.provider,
                "tool_provider_type": tool.tool_provider_type().value,
                "tool_parameters": deepcopy(tool.runtime.runtime_parameters),
                "tool_icon": tool.entity.identity.icon,
            },
        )
        try:
            yield from tool.invoke(session, user_id, tool_parameters, conversation_id, app_id, message_id)
        except Exception as e:
            meta.error = str(e)
            raise ToolEngineInvokeError(meta)
        finally:
            ended_at = datetime.now(UTC)
            meta.time_cost = (ended_at - started_at).total_seconds()
            yield meta

    @staticmethod
    def tool_response_to_str(tool_response: list[ToolInvokeMessage]) -> str:
        """Convert tool invoke messages into the plain-text observation shown to the model/user."""
        parts: list[str] = []
        json_parts: list[str] = []

        for response in tool_response:
            if response.type == ToolInvokeMessage.MessageType.TEXT:
                parts.append(cast(ToolInvokeMessage.TextMessage, response.message).text)
            elif response.type == ToolInvokeMessage.MessageType.LINK:
                parts.append(
                    f"result link: {cast(ToolInvokeMessage.TextMessage, response.message).text}."
                    + " please tell user to check it."
                )
            elif response.type in {ToolInvokeMessage.MessageType.IMAGE_LINK, ToolInvokeMessage.MessageType.IMAGE}:
                parts.append(
                    "image has been created and sent to user already, "
                    + "you do not need to create it, just tell the user to check it now."
                )
            elif response.type == ToolInvokeMessage.MessageType.JSON:
                json_message = cast(ToolInvokeMessage.JsonMessage, response.message)
                if json_message.suppress_output:
                    continue
                json_parts.append(
                    json.dumps(
                        safe_json_value(cast(ToolInvokeMessage.JsonMessage, response.message).json_object),
                        ensure_ascii=False,
                    )
                )
            elif response.type == ToolInvokeMessage.MessageType.VARIABLE:
                continue
            else:
                parts.append(str(response.message))

        # Add JSON parts, avoiding duplicates from text parts.
        if json_parts:
            existing_parts = set(parts)
            parts.extend(p for p in json_parts if p not in existing_parts)

        return "".join(parts)

    @staticmethod
    def _extract_tool_response_binary_and_text(
        tool_response: list[ToolInvokeMessage],
    ) -> Generator[ToolInvokeMessageBinary, None, None]:
        """
        Extract tool response binary
        """
        for response in tool_response:
            if response.type in {
                ToolInvokeMessage.MessageType.IMAGE_LINK,
                ToolInvokeMessage.MessageType.IMAGE,
                ToolInvokeMessage.MessageType.BINARY_LINK,
            }:
                mimetype = None
                if not response.meta:
                    raise ValueError("missing meta data")
                if response.meta.get("mime_type"):
                    mimetype = response.meta.get("mime_type")
                else:
                    with contextlib.suppress(Exception):
                        url = URL(cast(ToolInvokeMessage.TextMessage, response.message).text)
                        extension = url.suffix
                        guess_type_result, _ = guess_type(f"a{extension}")
                        if guess_type_result:
                            mimetype = guess_type_result

                if not mimetype:
                    mimetype = (
                        "image/jpeg"
                        if response.type != ToolInvokeMessage.MessageType.BINARY_LINK
                        else "application/octet-stream"
                    )

                yield ToolInvokeMessageBinary(
                    mimetype=response.meta.get("mime_type", mimetype),
                    url=cast(ToolInvokeMessage.TextMessage, response.message).text,
                )
            elif response.type == ToolInvokeMessage.MessageType.BLOB:
                if not response.meta:
                    raise ValueError("missing meta data")

                yield ToolInvokeMessageBinary(
                    mimetype=response.meta.get("mime_type", "application/octet-stream"),
                    url=cast(ToolInvokeMessage.TextMessage, response.message).text,
                )
            elif response.type == ToolInvokeMessage.MessageType.LINK:
                # check if there is a mime type in meta
                if response.meta and "mime_type" in response.meta:
                    yield ToolInvokeMessageBinary(
                        mimetype=response.meta.get("mime_type", "application/octet-stream")
                        if response.meta
                        else "application/octet-stream",
                        url=cast(ToolInvokeMessage.TextMessage, response.message).text,
                    )

    @staticmethod
    def _create_message_files(
        tool_messages: Iterable[ToolInvokeMessageBinary],
        agent_message: Message,
        invoke_from: InvokeFrom,
        user_id: str,
    ) -> list[str]:
        """
        Create message files produced by a tool call.

        Tool file persistence is a side effect of agent execution. Use an
        independent transaction so this helper never commits or closes the
        caller's request-scoped session.

        :return: message file ids
        """
        result = []

        with sessionmaker(bind=db.engine, expire_on_commit=False).begin() as session:
            for message in tool_messages:
                # extract tool file id from url
                tool_file_id = message.url.split("/")[-1].split(".")[0]
                message_file = MessageFile(
                    message_id=agent_message.id,
                    type=ToolEngine._resolve_tool_file_type(message),
                    transfer_method=FileTransferMethod.TOOL_FILE,
                    belongs_to=MessageFileBelongsTo.ASSISTANT,
                    url=message.url,
                    upload_file_id=tool_file_id,
                    created_by_role=(
                        CreatorUserRole.ACCOUNT
                        if invoke_from in {InvokeFrom.EXPLORE, InvokeFrom.DEBUGGER}
                        else CreatorUserRole.END_USER
                    ),
                    created_by=user_id,
                )

                session.add(message_file)
                result.append(message_file.id)

        return result

    @staticmethod
    def _resolve_tool_file_type(message: ToolInvokeMessageBinary) -> FileType:
        if "image" in message.mimetype:
            return FileType.IMAGE
        elif "video" in message.mimetype:
            return FileType.VIDEO
        elif "audio" in message.mimetype:
            return FileType.AUDIO
        elif "text" in message.mimetype or "pdf" in message.mimetype:
            return FileType.DOCUMENT
        else:
            return FileType.CUSTOM

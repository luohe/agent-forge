"""Adapter from the shared SessionGateway port to the existing Node Agent client."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import PurePosixPath
from typing import Any

import httpx

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.application.session_runtime.contracts import (
    RuntimeEvent,
    RuntimeInput,
    RuntimeStreamItem,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceUnavailable,
    RuntimeContainerGone,
    UnsupportedRuntimeCommand,
)
from core.agent_sdk.exceptions import RunnerContainerGone

_EVENT_TYPES = {
    "message_accepted": "accepted",
    "message": "text",
    "agent_thought": "tool",
    "message_end": "terminal",
    "error": "terminal",
    "system": "system",
}
_ENVELOPE_KEYS = frozenset(
    {"event", "session_id", "sdk_session_id", "run_id", "sequence", "sdk_uuid", "event_id"}
)


def _call_node[Result](operation: Callable[[], Result]) -> Result:
    try:
        return operation()
    except RunnerContainerGone as error:
        raise RuntimeContainerGone(str(error)) from error
    except httpx.RequestError as error:
        raise InstanceUnavailable("runtime node is unreachable") from error


class NodeSessionGateway:
    """Translate backend-neutral session commands and events at the Node boundary."""

    def __init__(self, client: NodeAgentClient) -> None:
        self._client = client

    def send(self, app_id: str, session_id: str, runtime_input: RuntimeInput) -> dict[str, Any]:
        body = {
            "client_message_id": runtime_input.client_message_id,
            "text": runtime_input.text,
            "files": self._workspace_files(runtime_input),
        }
        return _call_node(lambda: self._client.inject_message(app_id, session_id, body))

    def subscribe(self, app_id: str, session_id: str) -> NodeEventSubscription:
        """Open the events SSE eagerly, then hand back a closeable subscription.

        The Node round-trip and its status check happen here (synchronously), so a
        ``RunnerContainerGone`` — or any other open failure — is raised before the
        caller builds a streaming HTTP response. The returned subscription iterates
        the already-open body, re-framing bytes to neutral stream items, and closes
        the upstream connection on exhaustion or explicit ``close()``.
        """
        stream = _call_node(lambda: self._client.open_event_stream(app_id, session_id))
        return NodeEventSubscription(stream)

    def stop(self, app_id: str, target: StopTarget) -> dict[str, Any]:
        return _call_node(lambda: self._client.stop(app_id, target.session_id))

    def list_sessions(self, app_id: str) -> list[dict[str, Any]]:
        return _call_node(lambda: self._client.list_sessions(app_id))

    def history(self, app_id: str, session_id: str) -> list[dict[str, Any]]:
        return _call_node(lambda: self._client.get_messages(app_id, session_id))

    def upload(self, app_id: str, filename: str, content: bytes) -> dict[str, Any]:
        return _call_node(lambda: self._client.upload(app_id, filename, content))

    @staticmethod
    def _workspace_files(runtime_input: RuntimeInput) -> list[dict[str, str]]:
        files: list[dict[str, str]] = []
        for attachment in runtime_input.attachments:
            if attachment.kind != "workspace_file":
                raise UnsupportedRuntimeCommand(f"attachment kind {attachment.kind!r} is not supported")
            files.append(
                {
                    "path": attachment.reference,
                    "name": attachment.name or PurePosixPath(attachment.reference).name,
                }
            )
        return files


class NodeEventSubscription:
    """An already-open Node events stream re-framed to neutral stream items.

    The upstream connection is opened before this wraps it, so iteration only
    reads the body. Bytes are buffered and split on the SSE frame separator so a
    multi-byte UTF-8 character split across HTTP chunks is decoded intact; a
    mid-body ``RunnerContainerGone`` maps to the neutral fault. ``close`` releases
    the upstream connection and is safe to call more than once (client disconnect,
    ``generator.close()``), so the pooled connection never leaks.
    """

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def __iter__(self) -> Iterator[RuntimeStreamItem]:
        buffer = b""
        try:
            for chunk in self._stream:
                buffer += chunk
                frames = buffer.split(b"\n\n")
                buffer = frames.pop()
                for frame in frames:
                    item = _runtime_stream_item_from_sse_frame(frame.decode("utf-8"))
                    if item is not None:
                        yield item
            if buffer:
                item = _runtime_stream_item_from_sse_frame(buffer.decode("utf-8"))
                if item is not None:
                    yield item
        except RunnerContainerGone as error:
            raise RuntimeContainerGone(str(error)) from error
        finally:
            self.close()

    def close(self) -> None:
        self._stream.close()


def _runtime_stream_item_from_sse_frame(frame: str) -> RuntimeStreamItem | None:
    frame = frame.strip()
    if not frame:
        return None
    if frame.startswith(":"):
        return RuntimeStreamItem.heartbeat(f"{frame}\n\n")
    if not frame.startswith("data:"):
        return None
    try:
        payload = json.loads(frame[len("data:") :].strip())
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None

    event_name = str(payload.get("event", "system"))
    return RuntimeStreamItem.runtime_event(
        RuntimeEvent(
            type=_EVENT_TYPES.get(event_name, "system"),
            session_id=str(payload.get("session_id", "")),
            sdk_session_id=payload.get("sdk_session_id"),
            run_id=payload.get("run_id"),
            sequence=int(payload.get("sequence", 0)),
            event_id=payload.get("event_id") or payload.get("sdk_uuid"),
            payload={key: value for key, value in payload.items() if key not in _ENVELOPE_KEYS},
        )
    )

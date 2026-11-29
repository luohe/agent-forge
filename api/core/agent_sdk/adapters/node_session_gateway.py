"""Adapter from the shared SessionGateway port to the existing Node Agent client."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Literal

import httpx

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.application.attachments.content import AttachmentContent
from core.agent_sdk.application.attachments.errors import (
    AttachmentInvalid,
    AttachmentLimitExceeded,
    AttachmentNotFound,
    AttachmentStateUnavailable,
    AttachmentTooLarge,
    AttachmentUnsupported,
    AttachmentUploadNotFound,
    AttachmentUploadNotReady,
)
from core.agent_sdk.application.contracts import RunExecutionPolicy
from core.agent_sdk.application.session_management.contracts import RunStatus
from core.agent_sdk.application.session_management.errors import RuntimeUnavailable
from core.agent_sdk.application.session_runtime.contracts import (
    RuntimeEvent,
    RuntimeInput,
    RuntimeInstanceKey,
    RuntimeStreamItem,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceUnavailable,
    InteractionAlreadyResolved,
    InteractionNotFound,
    RunNotActive,
    RuntimeContainerGone,
    RuntimeControlRejected,
    RuntimeProtocolViolation,
    SessionBusy,
    UnsupportedRuntimeCommand,
)
from core.agent_sdk.exceptions import RunnerContainerGone
from core.agent_sdk.permission_modes import SessionPermissionMode

_EVENT_TYPES: dict[str, Any] = {
    "message_accepted": "accepted",
    "message_committed": "committed",
    "message": "text",
    "thinking": "thinking",
    "agent_thought": "tool",
    "message_end": "terminal",
    "error": "terminal",
    "system": "system",
    "interaction_required": "interaction_required",
    "interaction_resolved": "interaction_resolved",
    "runtime_state": "runtime_state",
}
_ENVELOPE_KEYS = frozenset({"event", "session_id", "sdk_session_id", "run_id", "sequence", "sdk_uuid", "event_id"})
_ATTACHMENT_NODE_ERRORS: dict[tuple[int, str], type[Exception]] = {
    (404, "attachment_not_found"): AttachmentNotFound,
    (413, "attachment_too_large"): AttachmentTooLarge,
    (415, "attachment_unsupported"): AttachmentUnsupported,
    (422, "attachment_invalid"): AttachmentInvalid,
    (422, "attachment_limit_exceeded"): AttachmentLimitExceeded,
    (404, "upload_not_found"): AttachmentUploadNotFound,
    (409, "upload_not_ready"): AttachmentUploadNotReady,
    (503, "attachment_upload_unavailable"): AttachmentStateUnavailable,
}


def _call_node[Result](operation: Callable[[], Result]) -> Result:
    try:
        return operation()
    except RunnerContainerGone as error:
        raise RuntimeContainerGone(str(error)) from error
    except httpx.HTTPStatusError as error:
        try:
            payload = error.response.json()
            code = payload.get("code") if isinstance(payload, dict) else None
        except (TypeError, ValueError):
            code = None
        if isinstance(code, str):
            attachment_error = _ATTACHMENT_NODE_ERRORS.get((error.response.status_code, code))
            if attachment_error is not None:
                raise attachment_error(code) from error
        if error.response.status_code == 404 and code == "interaction_not_found":
            raise InteractionNotFound("interaction does not exist") from error
        if error.response.status_code == 409:
            if code == "runtime_control_rejected":
                raise RuntimeControlRejected("runtime rejected control command") from error
            if code == "session_busy":
                raise SessionBusy("session already has an active run") from error
            if code == "run_not_active":
                raise RunNotActive("target run is not active") from error
            if code == "interaction_already_resolved":
                raise InteractionAlreadyResolved("interaction has already been resolved") from error
            if code == "runner_starting":
                raise InstanceInitializing("runtime container is starting") from error
        raise
    except httpx.RequestError as error:
        raise InstanceUnavailable("runtime node is unreachable") from error


def _node_error_code(error: httpx.HTTPStatusError) -> str | None:
    try:
        payload = error.response.json()
        return payload.get("code") if isinstance(payload, dict) else None
    except (TypeError, ValueError):
        return None


class NodeSessionGateway:
    """Translate backend-neutral session commands and events at the Node boundary."""

    def __init__(self, client: NodeAgentClient) -> None:
        self._client = client

    @staticmethod
    def _actor_fields(runtime_input: RuntimeInput) -> dict[str, str]:
        """Project per-request actor and Dify executor identity into the Node body.

        ``actor_type``/``actor_id`` are carried as plain optional fields so the
        Node can record a ``session → actor`` link used for knowledge retrieval
        (search & eager) — the real requesting identity, never an app owner.
        ``session_key`` is independent of the platform/Claude session id and is
        consumed only by stateful Dify tool calls.
        """
        fields: dict[str, str] = {}
        if runtime_input.actor_type is not None:
            fields["actor_type"] = runtime_input.actor_type
        if runtime_input.actor_id is not None:
            fields["actor_id"] = runtime_input.actor_id
        if runtime_input.session_key:
            fields["session_key"] = runtime_input.session_key
        return fields

    def send(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        runtime_input: RuntimeInput,
        *,
        instance_id: str,
        generation: int,
        tenant_id: str,
    ) -> dict[str, Any]:
        if runtime_input.attachments:
            files: list[dict[str, str]] = []
            for attachment in runtime_input.attachments:
                if attachment.kind != "workspace_file":
                    raise UnsupportedRuntimeCommand(f"attachment kind {attachment.kind!r} is not supported")
                files.append(
                    {
                        "path": attachment.reference,
                        "name": attachment.name or attachment.reference.rsplit("/", 1)[-1],
                    }
                )
            body = {
                "client_message_id": runtime_input.client_message_id,
                "text": runtime_input.text,
                "files": files,
                **self._actor_fields(runtime_input),
            }
            return _call_node(
                lambda: self._client.inject_message(
                    key, session_id, body, instance_id=instance_id, generation=generation
                )
            )
        if not instance_id and not runtime_input.upload_ids:
            body = {
                "client_message_id": runtime_input.client_message_id,
                "text": runtime_input.text,
                "files": [],
                **self._actor_fields(runtime_input),
            }
            return _call_node(
                lambda: self._client.inject_message(
                    key, session_id, body, instance_id=instance_id, generation=generation
                )
            )
        body = {
            "client_message_id": runtime_input.client_message_id,
            "text": runtime_input.text,
            "upload_ids": runtime_input.upload_ids,
            "tenant_id": tenant_id,
            **self._actor_fields(runtime_input),
        }
        return _call_node(
            lambda: self._client.inject_message(key, session_id, body, instance_id=instance_id, generation=generation)
        )

    def execute_run(self, key: RuntimeInstanceKey, session_id: str, runtime_input: RuntimeInput) -> NodeRunExecution:
        policy = RunExecutionPolicy.blocking() if runtime_input.response_mode == "blocking" else RunExecutionPolicy()
        body = {
            "client_message_id": runtime_input.client_message_id,
            "text": runtime_input.text,
            "files": self._workspace_files(runtime_input),
            "execution_policy": policy.model_dump(mode="json"),
            "ephemeral": runtime_input.ephemeral,
            **self._actor_fields(runtime_input),
        }
        # None omits the field so chat neither writes nor clears. "" is sent
        # so a trigger fire with a blank prompt deletes the stored instruction.
        if runtime_input.trigger_instruction is not None:
            body["trigger_instruction"] = runtime_input.trigger_instruction
        stream = _call_node(lambda: self._client.open_run(key, session_id, body))
        run_id = stream.run_id
        if not isinstance(run_id, str) or not run_id:
            stream.close()
            raise RuntimeProtocolViolation("atomic Run response omitted X-Run-ID")
        return NodeRunExecution(stream, session_id=session_id, run_id=run_id)

    @staticmethod
    def _workspace_files(runtime_input: RuntimeInput) -> list[dict[str, str]]:
        files: list[dict[str, str]] = []
        for attachment in runtime_input.attachments:
            if attachment.kind != "workspace_file":
                raise UnsupportedRuntimeCommand(f"attachment kind {attachment.kind!r} is not supported")
            files.append(
                {
                    "path": attachment.reference,
                    "name": attachment.name or attachment.reference.rsplit("/", 1)[-1],
                }
            )
        return files

    def subscribe(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        *,
        actor_type: str | None = None,
        actor_id: str | None = None,
    ) -> NodeEventSubscription:
        """Open the events SSE eagerly, then hand back a closeable subscription.

        The Node round-trip and its status check happen here (synchronously), so a
        ``RunnerContainerGone`` — or any other open failure — is raised before the
        caller builds a streaming HTTP response. The returned subscription iterates
        the already-open body, re-framing bytes to neutral stream items, and closes
        the upstream connection on exhaustion or explicit ``close()``.
        """
        stream = _call_node(
            lambda: self._client.open_event_stream(key, session_id, actor_type=actor_type, actor_id=actor_id)
        )
        return NodeEventSubscription(stream)

    def subscribe_app_events(self, key: RuntimeInstanceKey) -> NodeAppEventSubscription:
        """Open the Node app-events stream eagerly and hand back a raw relay.

        Same eager-open contract as ``subscribe``: a ``RunnerContainerGone`` — or
        any other open failure — is raised before the caller builds a streaming
        HTTP response. The returned subscription yields whole SSE frames verbatim
        (no parsing); ``close`` releases the upstream connection.
        """
        stream = _call_node(lambda: self._client.open_app_events(key))
        return NodeAppEventSubscription(stream)

    def stop(self, key: RuntimeInstanceKey, target: StopTarget, *, client_message_id: str) -> dict[str, Any]:
        return _call_node(
            lambda: self._client.stop(key, target.session_id, run_id=target.run_id, client_message_id=client_message_id)
        )

    def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> dict[str, Any]:
        return _call_node(lambda: self._client.resolve_interaction(key, session_id, request_id, decision))

    def set_permission_mode(
        self, key: RuntimeInstanceKey, session_id: str, mode: SessionPermissionMode, *, client_request_id: str
    ) -> dict[str, Any]:
        return _call_node(
            lambda: self._client.set_permission_mode(key, session_id, mode, client_request_id=client_request_id)
        )

    def set_model(
        self, key: RuntimeInstanceKey, session_id: str, model: str | None, *, client_request_id: str
    ) -> dict[str, Any]:
        return _call_node(lambda: self._client.set_model(key, session_id, model, client_request_id=client_request_id))

    def list_sessions(self, key: RuntimeInstanceKey) -> list[dict[str, Any]]:
        return _call_node(lambda: self._client.list_sessions(key))

    def history(self, key: RuntimeInstanceKey, session_id: str) -> list[dict[str, Any]]:
        return _call_node(lambda: self._client.get_messages(key, session_id))

    def delete(self, key: RuntimeInstanceKey, session_id: str) -> Literal["deleted", "busy", "failed"]:
        """Map one transcript delete against the Node to a literal verdict.

        ``unavailable`` is NOT a verdict: a transport failure (or a Node that
        cannot be resolved) raises :class:`RuntimeUnavailable` so the controller
        maps it to 503 (retryable) — the caller must not drop the Catalog row.
        """
        try:
            self._client.delete_session(key, session_id)
        except httpx.HTTPStatusError as error:
            code = _node_error_code(error)
            if error.response.status_code == 409 and code == "session_busy":
                return "busy"
            if error.response.status_code == 500 and code == "session_delete_failed":
                return "failed"
            raise
        except httpx.RequestError as error:
            raise RuntimeUnavailable("runtime node is unreachable") from error
        return "deleted"

    def delete_many(self, key: RuntimeInstanceKey, session_ids: list[str]) -> dict[str, list[str]]:
        """Batch-delete transcripts; the Node reports which ids it confirmed.

        A transport failure — including an HTTP error such as the runner JSON
        timeout — raises :class:`RuntimeUnavailable` (nothing was confirmed);
        otherwise the Node's ``deleted``/``busy`` lists are returned verbatim so
        the Catalog only drops rows the Node actually deleted.
        """
        try:
            result = self._client.delete_sessions(key, session_ids)
        except httpx.HTTPStatusError as error:
            raise RuntimeUnavailable("runtime node failed to delete sessions") from error
        except httpx.RequestError as error:
            raise RuntimeUnavailable("runtime node is unreachable") from error
        if not isinstance(result, dict):
            return {"deleted": [], "busy": []}
        deleted = result.get("deleted")
        busy = result.get("busy")
        return {
            "deleted": list(deleted) if isinstance(deleted, list) else [],
            "busy": list(busy) if isinstance(busy, list) else [],
        }

    def run_statuses(self, key: RuntimeInstanceKey, session_ids: list[str]) -> dict[str, RunStatus]:
        """Best-effort read-only running/idle projection; a failure yields ``{}``."""
        try:
            result = self._client.session_run_statuses(key, session_ids)
        except Exception:
            return {}
        if not isinstance(result, dict):
            return {}
        return {
            str(session_id): (RunStatus.RUNNING if value == "running" else RunStatus.IDLE)
            for session_id, value in result.items()
        }

    def attachment_content(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        instance_id: str,
        generation: int,
        download: bool,
    ) -> AttachmentContent:
        response = _call_node(
            lambda: self._client.get_attachment_content(
                key,
                session_id,
                message_uuid,
                block_index,
                instance_id=instance_id,
                generation=generation,
                download=download,
            )
        )
        disposition = response.headers.get("Content-Disposition", "")
        name = "attachment"
        if "filename*=UTF-8''" in disposition:
            from urllib.parse import unquote

            name = unquote(disposition.split("filename*=UTF-8''", 1)[1].split(";", 1)[0])
        return AttachmentContent(
            content=response.content,
            media_type=response.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0],
            name=name,
            previewable=disposition.startswith("inline"),
        )

    def upload(
        self,
        key: RuntimeInstanceKey,
        filename: str,
        content: bytes,
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        return _call_node(
            lambda: self._client.upload(
                key,
                filename,
                content,
                instance_id=instance_id,
                generation=generation,
            )
        )


class NodeRunExecution:
    """Validate a finite atomic Run stream against its trusted request identity."""

    def __init__(self, stream: Any, *, session_id: str, run_id: str) -> None:
        self._subscription = NodeEventSubscription(stream)
        self._session_id = session_id
        self.run_id = run_id
        self._closed = False

    def __iter__(self) -> Iterator[RuntimeStreamItem]:
        try:
            for item in self._subscription:
                event = item.event
                if event is not None and (event.session_id != self._session_id or event.run_id != self.run_id):
                    raise RuntimeProtocolViolation("atomic Run event identity does not match request and X-Run-ID")
                yield item
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._subscription.close()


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
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self._stream.close()


class NodeAppEventSubscription:
    """An already-open Node app-events stream passed through as raw SSE frames.

    Bytes are buffered and split on the SSE frame separator so a multi-byte UTF-8
    character split across HTTP chunks is decoded intact. Each whole frame
    (``data: ...`` or ``: ping``) is yielded verbatim — the Console relays it
    without parsing (contract §5.1: two-level byte passthrough). A mid-body
    ``RunnerContainerGone`` maps to the neutral fault. ``close`` releases the
    upstream connection and is safe to call more than once.
    """

    def __init__(self, stream: Any) -> None:
        self._stream = stream
        self._closed = False

    def __iter__(self) -> Iterator[str]:
        buffer = b""
        try:
            for chunk in self._stream:
                buffer += chunk
                frames = buffer.split(b"\n\n")
                buffer = frames.pop()
                for frame in frames:
                    yield frame.decode("utf-8") + "\n\n"
            if buffer:
                yield buffer.decode("utf-8") + "\n\n"
        except RunnerContainerGone as error:
            raise RuntimeContainerGone(str(error)) from error
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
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

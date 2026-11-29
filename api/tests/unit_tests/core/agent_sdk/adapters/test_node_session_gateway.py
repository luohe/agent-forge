from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import Mock

import httpx
import pytest

from core.agent_sdk.adapters.node_session_gateway import NodeSessionGateway
from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    RuntimeInput,
    RuntimeInstanceKey,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceUnavailable,
    InteractionAlreadyResolved,
    InteractionNotFound,
    RunNotActive,
    RuntimeContainerGone,
    RuntimeProtocolViolation,
    SessionBusy,
    UnsupportedRuntimeCommand,
)
from core.agent_sdk.exceptions import RunnerContainerGone


class _FakeEventStream:
    def __init__(self, sse_chunks: list[bytes], *, on_iter_error: Exception | None = None) -> None:
        self._sse_chunks = sse_chunks
        self._on_iter_error = on_iter_error
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        yield from self._sse_chunks
        if self._on_iter_error is not None:
            raise self._on_iter_error

    def close(self) -> None:
        self.closed = True


class FakeNodeClient:
    def __init__(
        self,
        sse_chunks: list[bytes] | None = None,
        *,
        open_error: Exception | None = None,
        iter_error: Exception | None = None,
        app_sse_chunks: list[bytes] | None = None,
    ) -> None:
        self._open_error = open_error
        self.opened_event_actor: tuple[str | None, str | None] | None = None
        self.event_stream = _FakeEventStream(sse_chunks or [], on_iter_error=iter_error)
        self.event_stream.run_id = "run-a"
        self.app_event_stream = _FakeEventStream(app_sse_chunks or [], on_iter_error=iter_error)
        self.opened_app_events: list[RuntimeInstanceKey] = []
        self.open_run = Mock(side_effect=self._open_run)
        self.inject_message = Mock(return_value={"accepted": True, "run_id": "run-a"})
        self.stop = Mock(return_value={"accepted": True})
        self.resolve_interaction = Mock(return_value={"accepted": True, "request_id": "ir-1"})
        self.set_permission_mode = Mock(return_value={"accepted": True})
        self.set_model = Mock(return_value={"accepted": True})
        self.list_sessions = Mock(return_value=[{"session_id": "session-a"}])
        self.get_messages = Mock(return_value=[{"role": "user", "content": "hello"}])
        self.attachment_response = httpx.Response(
            200,
            content=b"attachment body",
            headers={
                "Content-Type": "text/plain; charset=utf-8",
                "Content-Disposition": "inline; filename*=UTF-8''report%20final.txt",
            },
        )
        self.attachment_request: tuple[object, ...] | None = None

    def _open_run(self, key: RuntimeInstanceKey, session_id: str, body: dict) -> _FakeEventStream:
        if self._open_error is not None:
            raise self._open_error
        return self.event_stream

    def open_event_stream(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        *,
        actor_type: str | None = None,
        actor_id: str | None = None,
    ) -> _FakeEventStream:
        self.opened_event_actor = (actor_type, actor_id)
        if self._open_error is not None:
            raise self._open_error
        return self.event_stream

    def open_app_events(self, key: RuntimeInstanceKey) -> _FakeEventStream:
        self.opened_app_events.append(key)
        if self._open_error is not None:
            raise self._open_error
        return self.app_event_stream

    def get_attachment_content(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        instance_id: str,
        generation: int,
        download: bool,
    ) -> httpx.Response:
        self.attachment_request = (
            key,
            session_id,
            message_uuid,
            block_index,
            instance_id,
            generation,
            download,
        )
        return self.attachment_response


def _key() -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW)


def _send_identity() -> dict[str, str | int]:
    return {"instance_id": "instance-a", "generation": 3, "tenant_id": "tenant-a"}


def test_send_maps_workspace_attachments_to_node_files() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text="review this",
        attachments=[
            AttachmentRef(kind="workspace_file", reference="reports/q3.pdf", name="Quarter 3.pdf"),
            AttachmentRef(kind="workspace_file", reference="notes.txt"),
        ],
        metadata={"ignored": "at this boundary"},
    )

    result = gateway.send(_key(), "session-a", runtime_input, **_send_identity())

    assert result == {"accepted": True, "run_id": "run-a"}
    client.inject_message.assert_called_once_with(
        _key(),
        "session-a",
        {
            "client_message_id": "message-a",
            "text": "review this",
            "files": [
                {"path": "reports/q3.pdf", "name": "Quarter 3.pdf"},
                {"path": "notes.txt", "name": "notes.txt"},
            ],
        },
        instance_id="instance-a",
        generation=3,
    )


def test_send_forwards_runtime_fence_and_attachment_scope() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text="review this",
        upload_ids=["upload-a"],
    )

    result = gateway.send(_key(), "session-a", runtime_input, **_send_identity())

    assert result == {"accepted": True, "run_id": "run-a"}
    client.inject_message.assert_called_once_with(
        _key(),
        "session-a",
        {
            "client_message_id": "message-a",
            "text": "review this",
            "upload_ids": ["upload-a"],
            "tenant_id": "tenant-a",
        },
        instance_id="instance-a",
        generation=3,
    )


@pytest.mark.parametrize("kind", ["upload_file", "remote_url"])
def test_send_rejects_non_workspace_attachments(kind: str) -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        attachments=[AttachmentRef(kind=kind, reference="unsupported")],  # type: ignore[arg-type]
    )

    with pytest.raises(UnsupportedRuntimeCommand):
        gateway.send(_key(), "session-a", runtime_input, **_send_identity())

    client.inject_message.assert_not_called()


def test_execute_run_exposes_run_id_and_validated_runtime_items() -> None:
    client = FakeNodeClient(
        [
            b": ping\n\n",
            b'data: {"event":"message_accepted","session_id":"session-a","run_id":"run-a","sequence":0}\n\n',
            b'data: {"event":"message_end","session_id":"session-a","run_id":"run-a","sequence":1}\n\n',
        ]
    )
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(client_message_id="message-a", text="hello")

    execution = gateway.execute_run(_key(), "session-a", runtime_input)

    assert execution.run_id == "run-a"
    assert [item.kind for item in execution] == ["heartbeat", "event", "event"]
    client.open_run.assert_called_once_with(
        _key(),
        "session-a",
        {
            "client_message_id": "message-a",
            "text": "hello",
            "files": [],
            "execution_policy": {
                "response_mode": "streaming",
                "permission_mode": None,
                "disallowed_tools": [],
            },
            "ephemeral": False,
        },
    )
    assert client.event_stream.closed is True


def test_execute_run_rejects_missing_header_run_id_and_closes_stream() -> None:
    client = FakeNodeClient([])
    client.event_stream.run_id = None

    with pytest.raises(RuntimeProtocolViolation):
        NodeSessionGateway(client).execute_run(
            _key(), "session-a", RuntimeInput(client_message_id="message-a", text="hello")
        )

    assert client.event_stream.closed is True


@pytest.mark.parametrize(
    ("event_session_id", "event_run_id"),
    [("other-session", "run-a"), ("session-a", "other-run"), ("session-a", None)],
)
def test_execute_run_fails_closed_on_event_identity_mismatch(event_session_id: str, event_run_id: str | None) -> None:
    run_fragment = "null" if event_run_id is None else f'"{event_run_id}"'
    client = FakeNodeClient(
        [
            (
                f'data: {{"event":"message","session_id":"{event_session_id}",'
                f'"run_id":{run_fragment},"sequence":1,"answer":"nope"}}\n\n'
            ).encode()
        ]
    )
    execution = NodeSessionGateway(client).execute_run(
        _key(), "session-a", RuntimeInput(client_message_id="message-a", text="hello")
    )

    with pytest.raises(RuntimeProtocolViolation):
        list(execution)

    assert client.event_stream.closed is True


def test_execute_run_close_is_idempotent() -> None:
    client = FakeNodeClient([])
    client.event_stream.close = Mock()
    execution = NodeSessionGateway(client).execute_run(
        _key(), "session-a", RuntimeInput(client_message_id="message-a", text="hello")
    )

    execution.close()
    execution.close()

    client.event_stream.close.assert_called_once_with()


def test_subscribe_forwards_actor_to_the_event_stream_open() -> None:
    client = FakeNodeClient([])

    NodeSessionGateway(client).subscribe(_key(), "session-a", actor_type="end_user", actor_id="user-9")

    assert client.opened_event_actor == ("end_user", "user-9")


def test_subscribe_parses_node_sse_and_ignores_comments_and_empty_lines() -> None:
    client = FakeNodeClient(
        [
            b": ping\n\n",
            b'data: {"event":"message","session_id":"session-a","sdk_session_id":"sdk-a","run_id":"run-a",',
            b'"sequence":1,"sdk_uuid":"event-a","answer":"hello"}\n\n',
            b'\ndata: {"event":"message_end","session_id":"session-a","run_id":"run-a",'
            b'"sequence":2,"code":"completed"}\n\n',
            b'data: {"event":"error","session_id":"session-a","run_id":"run-b",'
            b'"sequence":3,"code":"agent_stopped","status":499}\n\n',
        ]
    )

    events = list(NodeSessionGateway(client).subscribe(_key(), "session-a"))

    assert [item.kind for item in events] == ["heartbeat", "event", "event", "event"]
    assert events[0].data == ": ping\n\n"
    assert events[1].event is not None
    assert events[1].event.event_id == "event-a"
    assert events[1].event.sdk_session_id == "sdk-a"
    assert events[1].event.payload == {"answer": "hello"}
    assert events[2].event is not None
    assert events[2].event.payload == {"code": "completed"}
    assert events[3].event is not None
    assert events[3].event.payload == {"code": "agent_stopped", "status": 499}


def test_subscribe_decodes_utf8_split_across_transport_chunks() -> None:
    wire = 'data: {"event":"message","session_id":"session-a","sequence":1,"answer":"界"}\n\n'.encode()
    split = wire.index("界".encode()) + 1
    client = FakeNodeClient([wire[:split], wire[split:]])

    items = list(NodeSessionGateway(client).subscribe(_key(), "session-a"))

    assert items[0].event is not None
    assert items[0].event.payload == {"answer": "界"}


def test_subscribe_ignores_malformed_data_but_preserves_heartbeat() -> None:
    client = FakeNodeClient([b"data: not-json\n\n", b": keep-alive\n\n"])

    items = list(NodeSessionGateway(client).subscribe(_key(), "session-a"))

    assert len(items) == 1
    assert items[0].kind == "heartbeat"
    assert items[0].data == ": keep-alive\n\n"


def test_stop_uses_target_session_id_and_other_reads_delegate() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)

    assert gateway.stop(
        _key(), StopTarget(session_id="session-target", run_id="run-a"), client_message_id="message-1"
    ) == {"accepted": True}
    assert gateway.list_sessions(_key()) == [{"session_id": "session-a"}]
    assert gateway.history(_key(), "session-a") == [{"role": "user", "content": "hello"}]
    client.stop.assert_called_once_with(_key(), "session-target", run_id="run-a", client_message_id="message-1")
    client.list_sessions.assert_called_once_with(_key())
    client.get_messages.assert_called_once_with(_key(), "session-a")


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (404, "attachment_not_found", "AttachmentNotFound"),
        (413, "attachment_too_large", "AttachmentTooLarge"),
        (415, "attachment_unsupported", "AttachmentUnsupported"),
        (422, "attachment_invalid", "AttachmentInvalid"),
        (422, "attachment_limit_exceeded", "AttachmentLimitExceeded"),
        (404, "upload_not_found", "AttachmentUploadNotFound"),
        (409, "upload_not_ready", "AttachmentUploadNotReady"),
    ],
)
def test_node_attachment_errors_map_to_stable_domain_faults(status: int, code: str, expected: str) -> None:
    from core.agent_sdk.application.attachments import errors as attachment_errors

    client = FakeNodeClient()
    response = httpx.Response(
        status,
        json={"code": code, "message": "untrusted downstream text"},
        request=httpx.Request("GET", "http://node/content"),
    )
    client.get_attachment_content = Mock(
        side_effect=httpx.HTTPStatusError("failed", request=response.request, response=response)
    )

    with pytest.raises(getattr(attachment_errors, expected)) as caught:
        NodeSessionGateway(client).attachment_content(
            _key(),
            "session-a",
            "message-a",
            2,
            instance_id="instance-a",
            generation=3,
            download=False,
        )

    assert str(caught.value) == code
    assert "untrusted downstream text" not in str(caught.value)


def test_attachment_content_builds_runtime_contract_from_node_response() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)

    content = gateway.attachment_content(
        _key(),
        "session-a",
        "message-a",
        2,
        instance_id="instance-a",
        generation=3,
        download=False,
    )

    assert content.content == b"attachment body"
    assert content.media_type == "text/plain"
    assert content.name == "report final.txt"
    assert content.previewable is True
    assert client.attachment_request == (_key(), "session-a", "message-a", 2, "instance-a", 3, False)


def test_subscribe_open_failure_maps_to_runtime_fault_before_iteration() -> None:
    client = FakeNodeClient(open_error=RunnerContainerGone("app-a"))
    with pytest.raises(RuntimeContainerGone):
        NodeSessionGateway(client).subscribe(_key(), "session-a")


@pytest.mark.parametrize("error_type", [httpx.ConnectError, httpx.ConnectTimeout])
@pytest.mark.parametrize("operation", ["send", "subscribe", "stop", "list_sessions", "history", "upload"])
def test_node_connection_failure_maps_to_instance_unavailable(operation: str, error_type) -> None:
    error = error_type("node unreachable", request=httpx.Request("GET", "http://node/events"))
    client = FakeNodeClient(open_error=error if operation == "subscribe" else None)
    gateway = NodeSessionGateway(client)

    if operation == "send":
        client.inject_message.side_effect = error
    elif operation == "stop":
        client.stop.side_effect = error
    elif operation == "list_sessions":
        client.list_sessions.side_effect = error
    elif operation == "history":
        client.get_messages.side_effect = error
    elif operation == "upload":
        client.upload = Mock(side_effect=error)

    def invoke() -> object:
        if operation == "send":
            return gateway.send(
                _key(),
                "session-a",
                RuntimeInput(client_message_id="message-a", text="hello"),
                **_send_identity(),
            )
        if operation == "subscribe":
            return gateway.subscribe(_key(), "session-a")
        if operation == "stop":
            return gateway.stop(_key(), StopTarget(session_id="session-a"), client_message_id="message-1")
        if operation == "list_sessions":
            return gateway.list_sessions(_key())
        if operation == "history":
            return gateway.history(_key(), "session-a")
        return gateway.upload(_key(), "file.txt", b"content", instance_id="instance-a", generation=3)

    with pytest.raises(InstanceUnavailable):
        invoke()


def test_subscribe_mid_body_failure_maps_and_closes_stream() -> None:
    client = FakeNodeClient(
        [b'data: {"event":"message","answer":"partial"}\n\n'],
        iter_error=RunnerContainerGone("app-a"),
    )
    subscription = NodeSessionGateway(client).subscribe(_key(), "session-a")
    with pytest.raises(RuntimeContainerGone):
        list(subscription)
    assert client.event_stream.closed is True


def test_subscribe_close_propagates_to_upstream_stream() -> None:
    client = FakeNodeClient([b": ping\n\n"])
    subscription = NodeSessionGateway(client).subscribe(_key(), "session-a")
    subscription.close()
    assert client.event_stream.closed is True


def test_subscribe_app_events_yields_raw_frames_verbatim_without_parsing() -> None:
    client = FakeNodeClient(
        app_sse_chunks=[
            b'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a",'
            b'"role":"preview","session_id":"session-a","seq":1}\n\n',
            b": ping\n\n",
        ]
    )
    subscription = NodeSessionGateway(client).subscribe_app_events(_key())
    frames = list(subscription)
    # two-level byte passthrough: the Envelope (``type``, not ``event``) must NOT
    # be parsed into RuntimeStreamItems — each whole frame is yielded verbatim.
    assert frames == [
        'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a",'
        '"role":"preview","session_id":"session-a","seq":1}\n\n',
        ": ping\n\n",
    ]
    assert client.opened_app_events == [_key()]
    assert client.app_event_stream.closed is True


def test_subscribe_app_events_open_failure_maps_to_runtime_fault() -> None:
    client = FakeNodeClient(open_error=RunnerContainerGone("app-a"))
    with pytest.raises(RuntimeContainerGone):
        NodeSessionGateway(client).subscribe_app_events(_key())


def test_subscribe_app_events_mid_body_failure_maps_and_closes_stream() -> None:
    client = FakeNodeClient(
        app_sse_chunks=[b'data: {"v":1,"type":"session_run_state_changed"}\n\n'],
        iter_error=RunnerContainerGone("app-a"),
    )
    subscription = NodeSessionGateway(client).subscribe_app_events(_key())
    with pytest.raises(RuntimeContainerGone):
        list(subscription)
    assert client.app_event_stream.closed is True


@pytest.mark.parametrize("operation", ["send", "subscribe_open", "stop", "list_sessions", "history"])
def test_runner_container_gone_is_mapped_to_runtime_fault(operation: str) -> None:
    runtime_input = RuntimeInput(client_message_id="message-a", text="hello")
    if operation == "subscribe_open":
        client = FakeNodeClient(open_error=RunnerContainerGone("app-a"))
    else:
        client = FakeNodeClient()
    gateway = NodeSessionGateway(client)

    if operation == "send":
        client.inject_message.side_effect = RunnerContainerGone("app-a")
    elif operation == "stop":
        client.stop.side_effect = RunnerContainerGone("app-a")
    elif operation == "list_sessions":
        client.list_sessions.side_effect = RunnerContainerGone("app-a")
    elif operation == "history":
        client.get_messages.side_effect = RunnerContainerGone("app-a")

    def invoke() -> object:
        if operation == "subscribe_open":
            return gateway.subscribe(_key(), "session-a")
        if operation == "send":
            return gateway.send(_key(), "session-a", runtime_input, **_send_identity())
        if operation == "stop":
            return gateway.stop(_key(), StopTarget(session_id="session-a"), client_message_id="message-1")
        if operation == "list_sessions":
            return gateway.list_sessions(_key())
        return gateway.history(_key(), "session-a")

    with pytest.raises(RuntimeContainerGone):
        invoke()


def test_resolve_interaction_delegates_to_node_client() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    decision = {"kind": "tool_permission", "behavior": "allow"}
    result = gateway.resolve_interaction(_key(), "session-a", "ir-1", decision)
    assert result == {"accepted": True, "request_id": "ir-1"}
    client.resolve_interaction.assert_called_once_with(_key(), "session-a", "ir-1", decision)


@pytest.mark.parametrize(
    ("status", "code", "error_type"),
    [
        (404, "interaction_not_found", InteractionNotFound),
        (409, "interaction_already_resolved", InteractionAlreadyResolved),
    ],
)
def test_interaction_faults_are_mapped_to_domain_errors(status: int, code: str, error_type: type[Exception]) -> None:
    client = FakeNodeClient()
    response = httpx.Response(status, json={"code": code}, request=httpx.Request("POST", "http://node"))
    client.resolve_interaction.side_effect = httpx.HTTPStatusError(
        "interaction failed", request=response.request, response=response
    )

    with pytest.raises(error_type):
        NodeSessionGateway(client).resolve_interaction(
            _key(), "session-a", "ir-1", {"kind": "tool_permission", "behavior": "allow"}
        )


def test_set_permission_mode_delegates_with_client_request_id() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    gateway.set_permission_mode(_key(), "session-a", "acceptEdits", client_request_id="c1")
    client.set_permission_mode.assert_called_once_with(_key(), "session-a", "acceptEdits", client_request_id="c1")


@pytest.mark.parametrize(
    ("code", "error_type"),
    [("session_busy", SessionBusy), ("run_not_active", RunNotActive)],
)
def test_run_conflicts_are_mapped_to_domain_faults(code: str, error_type: type[Exception]) -> None:
    client = FakeNodeClient()
    response = httpx.Response(409, json={"code": code}, request=httpx.Request("POST", "http://node"))
    client.open_run.side_effect = httpx.HTTPStatusError("conflict", request=response.request, response=response)

    with pytest.raises(error_type):
        NodeSessionGateway(client).execute_run(
            _key(), "session-a", RuntimeInput(client_message_id="message-a", text="hello")
        )


def test_runtime_control_rejection_is_mapped_to_domain_fault() -> None:
    from core.agent_sdk.application.session_runtime.errors import RuntimeControlRejected

    client = FakeNodeClient()
    response = httpx.Response(
        409, json={"code": "runtime_control_rejected"}, request=httpx.Request("POST", "http://node")
    )
    client.set_permission_mode.side_effect = httpx.HTTPStatusError(
        "rejected", request=response.request, response=response
    )
    gateway = NodeSessionGateway(client)

    with pytest.raises(RuntimeControlRejected):
        gateway.set_permission_mode(_key(), "session-a", "acceptEdits", client_request_id="c1")


def test_set_model_delegates_with_client_request_id() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    gateway.set_model(_key(), "session-a", "claude-opus-5", client_request_id="c1")
    client.set_model.assert_called_once_with(_key(), "session-a", "claude-opus-5", client_request_id="c1")


def test_send_stamps_requesting_actor_into_message_body() -> None:
    client = FakeNodeClient()
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text="hello",
        actor_type="end_user",
        actor_id="end-user-42",
    )

    gateway.send(_key(), "session-a", runtime_input, **_send_identity())

    client.inject_message.assert_called_once_with(
        _key(),
        "session-a",
        {
            "client_message_id": "message-a",
            "text": "hello",
            "upload_ids": [],
            "tenant_id": "tenant-a",
            "actor_type": "end_user",
            "actor_id": "end-user-42",
        },
        instance_id="instance-a",
        generation=3,
    )


def test_execute_run_stamps_requesting_actor_into_run_body() -> None:
    client = FakeNodeClient([b": ping\n\n"])
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text="hello",
        actor_type="end_user",
        actor_id="end-user-42",
    )

    gateway.execute_run(_key(), "session-a", runtime_input)

    client.open_run.assert_called_once_with(
        _key(),
        "session-a",
        {
            "client_message_id": "message-a",
            "text": "hello",
            "files": [],
            "actor_type": "end_user",
            "actor_id": "end-user-42",
            "execution_policy": {
                "response_mode": "streaming",
                "permission_mode": None,
                "disallowed_tools": [],
            },
            "ephemeral": False,
        },
    )


def test_execute_run_forwards_trigger_instruction() -> None:
    client = FakeNodeClient([b": ping\n\n"])
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text='{"body": 1}',
        trigger_instruction="总结本次事件。",
        response_mode="blocking",
    )

    gateway.execute_run(_key(), "session-a", runtime_input)

    body = client.open_run.call_args.args[2]
    assert body["trigger_instruction"] == "总结本次事件。"
    assert body["text"] == '{"body": 1}'


def test_execute_run_forwards_blank_trigger_instruction() -> None:
    client = FakeNodeClient([b": ping\n\n"])
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text='{"body": 1}',
        trigger_instruction="",
        response_mode="blocking",
    )

    gateway.execute_run(_key(), "session-a", runtime_input)

    body = client.open_run.call_args.args[2]
    assert body["trigger_instruction"] == ""


def test_session_key_is_forwarded_to_message_and_run_without_replacing_platform_id() -> None:
    client = FakeNodeClient([b": ping\n\n"])
    gateway = NodeSessionGateway(client)
    runtime_input = RuntimeInput(
        client_message_id="message-a",
        text="hello",
        session_key="browser-key-a",
    )

    gateway.send(_key(), "platform-session-a", runtime_input, **_send_identity())
    gateway.execute_run(_key(), "platform-session-a", runtime_input)

    assert client.inject_message.call_args.args[1] == "platform-session-a"
    assert client.inject_message.call_args.args[2]["session_key"] == "browser-key-a"
    assert client.open_run.call_args.args[1] == "platform-session-a"
    assert client.open_run.call_args.args[2]["session_key"] == "browser-key-a"

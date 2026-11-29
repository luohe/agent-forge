"""Transport characterization for the Preview Session Runtime entry point."""

from __future__ import annotations

from inspect import unwrap
from io import BytesIO
from unittest.mock import Mock

import httpx
import pytest
from flask import Flask
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    AttachmentConflictHTTPError,
    AttachmentInvalidHTTPError,
    AttachmentTooLargeHTTPError,
    AttachmentUploadUnavailableHTTPError,
    EmptyMessageHTTPError,
    MessageTooLargeHTTPError,
)
from controllers.console.agent.preview_sessions import (
    PreviewAppEventsApi,
    PreviewAttachmentUploadApi,
    PreviewSessionDetailApi,
    PreviewSessionEventsApi,
    PreviewSessionListApi,
    PreviewSessionMessagesApi,
    PreviewSessionStopApi,
)
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentIOError,
    AttachmentTooLarge,
)
from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    RuntimeEvent,
    RuntimeRole,
    RuntimeStreamItem,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeTargetNotFound,
)

AGENT_ID = "00000000-0000-0000-0000-0000000000a1"
SESSION_ID = "11111111-1111-1111-1111-111111111111"
CLIENT_MESSAGE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
UPLOAD_ID = "a" * 32


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


class _FakeSubscription:
    def __init__(self, items: list) -> None:
        self._items = items
        self.closed = False

    def __iter__(self):
        yield from self._items

    def close(self) -> None:
        self.closed = True


def _user() -> Mock:
    return Mock(id="account-a", current_tenant_id="tenant-a")


def _facade(monkeypatch) -> Mock:
    facade = Mock()
    monkeypatch.setattr("controllers.console.agent.preview_sessions.build_runtime_facade", Mock(return_value=facade))
    return facade


def _service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.preview_sessions.build_session_service", Mock(return_value=service))
    return service


def test_preview_routes_registered() -> None:
    assert _urls_for(PreviewAttachmentUploadApi) == {"/agent/<uuid:agent_id>/preview/attachments/uploads"}
    assert _urls_for(PreviewSessionListApi) == {"/agent/<uuid:agent_id>/preview/sessions"}
    assert _urls_for(PreviewSessionMessagesApi) == {
        "/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/messages"
    }
    assert _urls_for(PreviewSessionEventsApi) == {"/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/events"}
    assert _urls_for(PreviewAppEventsApi) == {"/agent/<uuid:agent_id>/preview/app-events"}
    assert _urls_for(PreviewSessionStopApi) == {"/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/stop"}
    assert _urls_for(PreviewSessionDetailApi) == {"/agent/<uuid:agent_id>/preview/sessions/<string:session_id>"}


def test_preview_attachment_upload_uses_authenticated_tenant_and_agent(app: Flask, monkeypatch) -> None:
    upload = Mock(return_value={"upload_id": UPLOAD_ID, "name": "note.txt", "media_type": "text/plain", "size": 5})
    monkeypatch.setattr("services.agent_runtime_composition.upload_agent_attachment", upload)
    api = PreviewAttachmentUploadApi()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        body, status = unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID)

    assert status == 201
    assert body["upload_id"] == UPLOAD_ID
    runtime_request = upload.call_args.args[0]
    assert runtime_request.role is RuntimeRole.PREVIEW
    assert runtime_request.principal.tenant_id == "tenant-a"
    assert runtime_request.requested_agent_id == AGENT_ID
    assert upload.call_args.kwargs == {
        "filename": "note.txt",
        "media_type": "text/plain",
        "content": b"hello",
    }


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AttachmentInvalid("invalid"), AttachmentInvalidHTTPError),
        (AttachmentTooLarge("large"), AttachmentTooLargeHTTPError),
        (AttachmentConflict("conflict"), AttachmentConflictHTTPError),
        (AttachmentIOError("unavailable"), AttachmentUploadUnavailableHTTPError),
    ],
)
def test_preview_attachment_upload_maps_node_errors(app: Flask, monkeypatch, error: Exception, expected: type) -> None:
    monkeypatch.setattr("services.agent_runtime_composition.upload_agent_attachment", Mock(side_effect=error))
    api = PreviewAttachmentUploadApi()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        with pytest.raises(expected) as caught:
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID)

    assert caught.value.data["code"] == expected.error_code


def test_node_attachment_error_code_is_translated_without_downstream_message() -> None:
    from services.agent_runtime_composition import _raise_attachment_upload_error

    request = httpx.Request("POST", "http://node/attachments/uploads")
    response = httpx.Response(
        422,
        json={"code": "attachment_invalid", "message": "untrusted details"},
        request=request,
    )
    downstream = httpx.HTTPStatusError("failed", request=request, response=response)

    with pytest.raises(AttachmentInvalid) as caught:
        _raise_attachment_upload_error(downstream)

    assert str(caught.value) == "attachment_invalid"
    assert "untrusted details" not in str(caught.value)


def test_preview_attachment_upload_hides_untrusted_node_error(app: Flask, monkeypatch) -> None:
    from core.agent_sdk.application.session_runtime.errors import InstanceUnavailable
    from services.agent_runtime_composition import _raise_attachment_upload_error

    request = httpx.Request("POST", "http://node/attachments/uploads")
    response = httpx.Response(500, json={"code": "internal_secret", "message": "sensitive"}, request=request)
    downstream = httpx.HTTPStatusError("failed", request=request, response=response)
    monkeypatch.setattr(
        "services.agent_runtime_composition.upload_agent_attachment",
        Mock(side_effect=lambda *_args, **_kwargs: _raise_attachment_upload_error(downstream)),
    )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        with pytest.raises(AppInstanceUnavailableHTTPError) as caught:
            unwrap(PreviewAttachmentUploadApi.post)(
                PreviewAttachmentUploadApi(), current_user=_user(), agent_id=AGENT_ID
            )

    assert isinstance(caught.value.__cause__, InstanceUnavailable)
    assert "sensitive" not in caught.value.description


def test_create_passes_trusted_preview_identity_to_shared_facade(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create.return_value = SESSION_ID
    api = PreviewSessionListApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions", method="POST"):
        body, status = unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID)

    assert (body, status) == ({"session_id": SESSION_ID}, 201)
    runtime_request = service.create.call_args.args[0]
    assert runtime_request.role is RuntimeRole.PREVIEW
    assert runtime_request.principal.tenant_id == "tenant-a"
    assert runtime_request.principal.actor_id == "account-a"
    assert runtime_request.requested_agent_id == AGENT_ID


def test_owner_chain_mismatch_remains_404(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.get_detail.side_effect = RuntimeTargetNotFound("agent not found")
    api = PreviewSessionDetailApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}", method="GET"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


def test_message_payload_guards_run_before_facade(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    api = PreviewSessionMessagesApi()
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "界" * 21846},
    ):
        with pytest.raises(MessageTooLargeHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": ""},
    ):
        with pytest.raises(EmptyMessageHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    facade.send.assert_not_called()


def test_preview_message_forwards_session_key_header(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.send.return_value = CommandAck(
        accepted=True,
        session_id=SESSION_ID,
        client_message_id=CLIENT_MESSAGE_ID,
        run_id="run-a",
    )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hi"},
        headers={"X-Session-Key": "browser-key-a"},
    ):
        body, status = unwrap(PreviewSessionMessagesApi.post)(
            PreviewSessionMessagesApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    assert status == 200
    assert body["session_id"] == SESSION_ID
    runtime_input = service.send.call_args.args[2]
    assert runtime_input.session_key == "browser-key-a"


def test_preview_message_rejects_legacy_files_payload(app: Flask, monkeypatch) -> None:
    from pydantic import ValidationError

    facade = _facade(monkeypatch)
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages",
        method="POST",
        json={
            "client_message_id": CLIENT_MESSAGE_ID,
            "text": "",
            "files": [{"path": "uploads/a.txt", "name": "a.txt"}],
        },
    ):
        with pytest.raises(ValidationError):
            unwrap(PreviewSessionMessagesApi.post)(
                PreviewSessionMessagesApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
            )
    facade.send.assert_not_called()


def test_runtime_initializing_maps_to_existing_409(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.send.side_effect = InstanceInitializing("starting")
    api = PreviewSessionMessagesApi()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hi"},
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


def test_events_keep_existing_preview_sse_names(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    facade.subscribe_events.return_value = _FakeSubscription(
        [
            RuntimeStreamItem.runtime_event(
                RuntimeEvent(
                    type="accepted",
                    session_id=SESSION_ID,
                    run_id="run-a",
                    sequence=0,
                    payload={"client_message_id": CLIENT_MESSAGE_ID},
                )
            ),
            RuntimeStreamItem.runtime_event(
                RuntimeEvent(
                    type="terminal",
                    session_id=SESSION_ID,
                    run_id="run-a",
                    sequence=1,
                    payload={"code": "completed"},
                )
            ),
        ]
    )
    api = PreviewSessionEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        response = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        body = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in response.response)

    assert response.headers["Content-Type"].startswith("text/event-stream")
    assert '"event":"message_accepted"' in body
    assert '"event":"message_end"' in body


def test_events_preserve_ping_and_sdk_session_id(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    facade.subscribe_events.return_value = _FakeSubscription(
        [
            RuntimeStreamItem.heartbeat(": ping\n\n"),
            RuntimeStreamItem.runtime_event(
                RuntimeEvent(
                    type="text",
                    session_id=SESSION_ID,
                    sdk_session_id="sdk-a",
                    sequence=1,
                    payload={"answer": "hi"},
                )
            ),
        ]
    )
    api = PreviewSessionEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        response = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        body = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in response.response)

    assert body.startswith(": ping\n\n")
    assert '"sdk_session_id":"sdk-a"' in body


def test_events_close_subscription_after_stream_drains(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    subscription = _FakeSubscription([RuntimeStreamItem.heartbeat(": ping\n\n")])
    facade.subscribe_events.return_value = subscription
    api = PreviewSessionEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        response = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        list(response.response)

    assert subscription.closed is True


def test_events_close_subscription_on_client_disconnect(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    subscription = _FakeSubscription(
        [RuntimeStreamItem.heartbeat(": ping\n\n"), RuntimeStreamItem.heartbeat(": ping\n\n")]
    )
    facade.subscribe_events.return_value = subscription
    api = PreviewSessionEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        response = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        stream = response.response
        next(iter(stream))
        stream.close()

    assert subscription.closed is True


def test_app_events_relay_raw_frames_verbatim_without_session(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    subscription = _FakeSubscription(
        [
            'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a","session_id":"s-other","seq":1}\n\n',
            ": ping\n\n",
        ]
    )
    facade.subscribe_app_events.return_value = subscription
    api = PreviewAppEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/app-events", method="GET"):
        response = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID)
        body = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in response.response)

    assert response.headers["Content-Type"].startswith("text/event-stream")
    # two-level byte passthrough: the Envelope is yielded verbatim (``type`` not
    # ``event``, original key order) and the ping comment is preserved.
    assert body == (
        'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a","session_id":"s-other","seq":1}\n\n: ping\n\n'
    )
    # app-scoped: subscribe_app_events takes only the runtime request, never a
    # session_id — the stream survives session switches.
    facade.subscribe_app_events.assert_called_once()
    facade.subscribe_events.assert_not_called()
    assert subscription.closed is True


def test_app_events_preflight_faults_before_response(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    facade.subscribe_app_events.side_effect = InstanceInitializing("starting")
    api = PreviewAppEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/app-events", method="GET"):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID)


@pytest.mark.parametrize(
    ("fault", "http_error"),
    [
        (RuntimeTargetNotFound("missing"), NotFound),
        (InstanceInitializing("starting"), AppInstanceInitializingHTTPError),
        (InstanceMaintenance("maintenance"), AppInstanceMaintenanceHTTPError),
        (InstanceUnavailable("unavailable"), AppInstanceUnavailableHTTPError),
    ],
)
def test_events_preflight_faults_before_response(
    app: Flask,
    monkeypatch,
    fault: Exception,
    http_error: type[Exception],
) -> None:
    facade = _facade(monkeypatch)
    facade.subscribe_events.side_effect = fault
    api = PreviewSessionEventsApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        with pytest.raises(http_error):
            unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


def test_detail_preserves_preview_wire_shape(app: Flask, monkeypatch) -> None:
    from datetime import datetime

    from core.agent_sdk.application.session_management.contracts import (
        AgentSessionStatus,
        AgentSessionSummary,
        RunStatus,
    )

    now = datetime(2026, 1, 2, 3, 4, 5)
    summary = AgentSessionSummary(
        id=SESSION_ID,
        title="hello",
        status=AgentSessionStatus.ACTIVE,
        run_status=RunStatus.IDLE,
        group_id=None,
        unread=False,
        revision=3,
        last_activity_at=now,
        created_at=now,
        updated_at=now,
        archived_at=None,
        auto_archived=None,
        transcript_status="available",
    )
    service = _service(monkeypatch)
    service.get_detail.return_value = {"session_id": SESSION_ID, "session": summary, "messages": []}
    api = PreviewSessionDetailApi()

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}", method="GET"):
        body, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)

    assert status == 200
    assert body == {
        "session_id": SESSION_ID,
        "session": {
            "id": SESSION_ID,
            "title": "hello",
            "status": "active",
            "run_status": "idle",
            "group_id": None,
            "unread": False,
            "revision": "3",
            "last_activity_at": "2026-01-02T03:04:05Z",
            "created_at": "2026-01-02T03:04:05Z",
            "updated_at": "2026-01-02T03:04:05Z",
            "archived_at": None,
            "auto_archived": None,
            "transcript_status": "available",
        },
        "messages": [],
    }


def test_stop_uses_current_run_semantics(app: Flask, monkeypatch) -> None:
    facade = _facade(monkeypatch)
    facade.stop.return_value = CommandAck(
        accepted=True,
        session_id=SESSION_ID,
        client_message_id=CLIENT_MESSAGE_ID,
    )
    api = PreviewSessionStopApi()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/stop",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID},
    ):
        body, status = unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)

    assert (body, status) == ({"accepted": True}, 200)
    assert facade.stop.call_args.args[1].run_id is None

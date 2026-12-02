from __future__ import annotations

from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError

from controllers.web import web_ns
from controllers.web.agent_sessions import (
    PublishedAppEventsApi,
    PublishedAttachmentUploadApi,
    PublishedRuntimeAvailabilityApi,
    PublishedSessionDetailApi,
    PublishedSessionEventsApi,
    PublishedSessionListApi,
    PublishedSessionMessagesApi,
    PublishedSessionStopApi,
)
from controllers.web.error import MessageTooLargeHTTPError
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentIOError,
    AttachmentTooLarge,
)
from core.agent_sdk.application.session_runtime.contracts import CommandAck, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import RuntimeTargetNotFound

SESSION_ID = "11111111-1111-1111-1111-111111111111"
CLIENT_MESSAGE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
UPLOAD_ID = "a" * 32


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-a", tenant_id="tenant-a")


def _end_user() -> SimpleNamespace:
    return SimpleNamespace(id="end-user-a", tenant_id="tenant-a")


def _routes_by_resource() -> dict:
    return {route.resource: route.urls for route in web_ns.resources}


def _service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_session_service", Mock(return_value=service))
    return service


class _FakeSubscription:
    def __init__(self, items: list) -> None:
        self._items = items
        self.closed = False

    def __iter__(self):
        yield from self._items

    def close(self) -> None:
        self.closed = True


def test_published_transport_is_registered_on_expected_paths() -> None:
    # Phase 2 attaches the published transport. Each API class must be reachable at
    # its canonical /agent/sessions path (no collision with conversation/message).
    routes = _routes_by_resource()
    assert routes[PublishedAttachmentUploadApi] == ("/agent/attachments/uploads",)
    assert routes[PublishedSessionListApi] == ("/agent/sessions",)
    assert routes[PublishedSessionDetailApi] == ("/agent/sessions/<string:session_id>",)
    assert routes[PublishedSessionMessagesApi] == ("/agent/sessions/<string:session_id>/messages",)
    assert routes[PublishedSessionEventsApi] == ("/agent/sessions/<string:session_id>/events",)
    assert routes[PublishedAppEventsApi] == ("/agent/app-events",)
    assert routes[PublishedRuntimeAvailabilityApi] == ("/agent/availability",)
    assert routes[PublishedSessionStopApi] == ("/agent/sessions/<string:session_id>/stop",)


def test_published_availability_uses_authenticated_app_scope(app: Flask, monkeypatch) -> None:
    probe = Mock(return_value={"available": False, "reason": "node_maintenance"})
    monkeypatch.setattr("services.agent_runtime_availability.get_app_runtime_availability", probe)
    monkeypatch.setattr(
        "controllers.web.agent_sessions.session_factory.create_session",
        lambda: nullcontext(SimpleNamespace()),
    )

    with app.test_request_context("/api/agent/availability"):
        body, status = PublishedRuntimeAvailabilityApi().get(_app(), _end_user())

    assert status == 200
    assert body == {"available": False, "reason": "node_maintenance"}
    assert probe.call_args.args[1] == "app-a"


def test_published_attachment_upload_uses_authenticated_app_scope(app: Flask, monkeypatch) -> None:
    upload = Mock(return_value={"upload_id": UPLOAD_ID, "name": "note.txt", "media_type": "text/plain", "size": 5})
    monkeypatch.setattr("services.agent_runtime_composition.upload_agent_attachment", upload)

    with app.test_request_context(
        "/api/agent/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        body, status = PublishedAttachmentUploadApi().post(_app(), _end_user())

    assert status == 201
    assert body["upload_id"] == UPLOAD_ID
    runtime_request = upload.call_args.args[0]
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert upload.call_args.kwargs == {
        "filename": "note.txt",
        "media_type": "text/plain",
        "content": b"hello",
    }


@pytest.mark.parametrize(
    ("error", "error_name"),
    [
        (AttachmentInvalid("invalid"), "AttachmentInvalidHTTPError"),
        (AttachmentTooLarge("large"), "AttachmentTooLargeHTTPError"),
        (AttachmentConflict("conflict"), "AttachmentConflictHTTPError"),
        (AttachmentIOError("unavailable"), "AttachmentUploadUnavailableHTTPError"),
    ],
)
def test_published_attachment_upload_maps_node_errors(
    app: Flask, monkeypatch, error: Exception, error_name: str
) -> None:
    from controllers.web import error as web_errors

    monkeypatch.setattr("services.agent_runtime_composition.upload_agent_attachment", Mock(side_effect=error))

    with app.test_request_context(
        "/api/agent/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        with pytest.raises(getattr(web_errors, error_name)) as caught:
            PublishedAttachmentUploadApi().post(_app(), _end_user())

    assert caught.value.data["code"] == caught.value.error_code


def test_create_uses_authenticated_app_identity_and_published_role(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create.return_value = SESSION_ID
    api = PublishedSessionListApi()

    with app.test_request_context("/api/agent/sessions", method="POST"):
        body, status = api.post(_app(), _end_user())

    assert status == 201
    assert body["session_id"] == SESSION_ID
    runtime_request = service.create.call_args.args[0]
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.requested_agent_id is None
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert runtime_request.principal.actor_id == "end-user-a"


def test_message_rejects_client_identity_spoof_fields(app: Flask, monkeypatch) -> None:
    facade = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={
            "client_message_id": CLIENT_MESSAGE_ID,
            "text": "hello",
            "tenant_id": "tenant-b",
            "app_id": "app-b",
            "role": "preview",
        },
    ):
        with pytest.raises(ValidationError):
            api.post(_app(), _end_user(), SESSION_ID)
    facade.send.assert_not_called()


def test_web_principal_owner_mismatch_never_calls_facade(app: Flask, monkeypatch) -> None:
    # An owner-chain mismatch is a fail-closed 404 (Agent not found), and the facade
    # is never reached — the mismatch is caught before any runtime access.
    from werkzeug.exceptions import NotFound

    facade = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    api = PublishedSessionListApi()

    with app.test_request_context("/api/agent/sessions", method="POST"):
        with pytest.raises(NotFound) as exc_info:
            api.post(
                _app(),
                SimpleNamespace(id="end-user-a", tenant_id="tenant-b"),
            )
    assert exc_info.value.description == "Agent not found"
    facade.create_session.assert_not_called()


@pytest.mark.parametrize("upload_ids", [[], [UPLOAD_ID]], ids=["text-only", "text-with-attachment"])
def test_published_message_rejects_utf8_text_over_64_kib_before_facade(
    app: Flask, monkeypatch, upload_ids: list[str]
) -> None:
    facade = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={
            "client_message_id": CLIENT_MESSAGE_ID,
            "text": "界" * 21846,
            "upload_ids": upload_ids,
        },
    ):
        with pytest.raises(MessageTooLargeHTTPError) as caught:
            PublishedSessionMessagesApi().post(_app(), _end_user(), SESSION_ID)

    assert caught.value.error_code == "message_too_large"
    assert caught.value.code == 413
    facade.send.assert_not_called()


def test_message_enters_shared_facade_with_published_request(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.send.return_value = CommandAck(
        accepted=True,
        session_id=SESSION_ID,
        client_message_id=CLIENT_MESSAGE_ID,
    )
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hello"},
    ):
        body, status = api.post(_app(), _end_user(), SESSION_ID)

    assert status == 200
    assert body["accepted"] is True
    runtime_request, session_id, runtime_input = service.send.call_args.args
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert session_id == SESSION_ID
    assert runtime_input.text == "hello"
    assert service.send.call_args.kwargs == {"group_id": None, "agent_id": None}


# --- runtime fault translation: fail-closed, existence not leaked ------------


def _service_raising(exc: Exception, monkeypatch) -> Mock:
    service = Mock()
    service.get_detail.side_effect = exc
    service.send.side_effect = exc
    monkeypatch.setattr("controllers.web.agent_sessions.build_session_service", Mock(return_value=service))
    return service


def test_unpublished_and_unknown_agent_return_identical_404(app: Flask, monkeypatch) -> None:
    # Existence-leak regression anchor: an unpublished agent (AgentNotPublished) and
    # a nonexistent/unauthorized one (RuntimeTargetNotFound) must be indistinguishable
    # to the end user — same status, same body.
    from werkzeug.exceptions import NotFound

    from core.agent_sdk.application.session_runtime.errors import AgentNotPublished

    faults = []
    for exc in (AgentNotPublished("no published config"), RuntimeTargetNotFound("agent not found")):
        _service_raising(exc, monkeypatch)
        api = PublishedSessionDetailApi()
        with app.test_request_context(f"/api/agent/sessions/{SESSION_ID}", method="GET"):
            with pytest.raises(NotFound) as exc_info:
                api.get(_app(), _end_user(), SESSION_ID)
        faults.append((exc_info.value.code, exc_info.value.description))

    assert faults[0] == faults[1]
    assert faults[0] == (404, "Agent not found")


def test_instance_initializing_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceInitializingHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceInitializing

    _service_raising(InstanceInitializing("provisioning"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hello"},
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_instance_maintenance_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceMaintenanceHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceMaintenance

    _service_raising(InstanceMaintenance("maintenance"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hello"},
    ):
        with pytest.raises(AppInstanceMaintenanceHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_instance_unavailable_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceUnavailableHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceUnavailable

    _service_raising(InstanceUnavailable("node down"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hello"},
    ):
        with pytest.raises(AppInstanceUnavailableHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_unsupported_attachment_maps_to_422(app: Flask, monkeypatch) -> None:
    from controllers.web.error import UnsupportedAttachmentHTTPError
    from core.agent_sdk.application.session_runtime.errors import UnsupportedAttachment

    _service_raising(UnsupportedAttachment("no attachments"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": CLIENT_MESSAGE_ID, "text": "hello"},
    ):
        with pytest.raises(UnsupportedAttachmentHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_app_events_relay_raw_frames_verbatim_without_session(app: Flask, monkeypatch) -> None:
    facade = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    subscription = _FakeSubscription(
        [
            'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a","session_id":"s-other","seq":1}\n\n',
            ": ping\n\n",
        ]
    )
    facade.subscribe_app_events.return_value = subscription
    api = PublishedAppEventsApi()

    with app.test_request_context("/api/agent/app-events", method="GET"):
        response = api.get(_app(), _end_user())
        body = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in response.response)

    assert response.headers["Content-Type"].startswith("text/event-stream")
    # two-level byte passthrough: the Envelope is yielded verbatim (``type`` not
    # ``event``, original key order) and the ping comment is preserved.
    assert body == (
        'data: {"v":1,"type":"session_run_state_changed","app_id":"app-a","session_id":"s-other","seq":1}\n\n: ping\n\n'
    )
    # app-scoped: subscribe_app_events takes only the published request, never a
    # session_id — the stream survives session switches.
    facade.subscribe_app_events.assert_called_once()
    facade.subscribe_events.assert_not_called()
    assert subscription.closed is True

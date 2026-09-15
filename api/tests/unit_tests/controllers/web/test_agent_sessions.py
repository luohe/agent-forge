from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError

from controllers.web import web_ns
from controllers.web.agent_sessions import (
    PublishedAttachmentUploadApi,
    PublishedSessionDetailApi,
    PublishedSessionEventsApi,
    PublishedSessionListApi,
    PublishedSessionMessagesApi,
    PublishedSessionStopApi,
)
from core.agent_sdk.application.session_runtime.contracts import (
    CommandAck,
    ConfigIdentity,
    RuntimeRole,
    SessionSummary,
)
from core.agent_sdk.application.session_runtime.errors import RuntimeTargetNotFound

SESSION_ID = "11111111-1111-1111-1111-111111111111"
CONFIG = ConfigIdentity(
    role=RuntimeRole.PUBLISHED,
    source_kind="frozen_snapshot",
    source_id="snapshot-a",
    version="1",
    fingerprint="fingerprint-a",
)


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-a", tenant_id="tenant-a")


def _end_user() -> SimpleNamespace:
    return SimpleNamespace(id="end-user-a", tenant_id="tenant-a")


def _routes_by_resource() -> dict:
    return {route.resource: route.urls for route in web_ns.resources}


def test_published_transport_is_registered_on_expected_paths() -> None:
    # Phase 2 attaches the published transport. Each API class must be reachable at
    # its canonical /agent/sessions path (no collision with conversation/message).
    routes = _routes_by_resource()
    assert routes[PublishedAttachmentUploadApi] == ("/agent/attachments/uploads",)
    assert routes[PublishedSessionListApi] == ("/agent/sessions",)
    assert routes[PublishedSessionDetailApi] == ("/agent/sessions/<uuid:session_id>",)
    assert routes[PublishedSessionMessagesApi] == ("/agent/sessions/<uuid:session_id>/messages",)
    assert routes[PublishedSessionEventsApi] == ("/agent/sessions/<uuid:session_id>/events",)
    assert routes[PublishedSessionStopApi] == ("/agent/sessions/<uuid:session_id>/stop",)


def test_published_attachment_upload_uses_authenticated_app_scope(app: Flask, monkeypatch) -> None:
    upload = Mock(return_value={"upload_id": "upload-a", "name": "note.txt", "media_type": "text/plain", "size": 5})
    monkeypatch.setattr("services.agent_runtime_composition.upload_agent_attachment", upload)

    with app.test_request_context(
        "/api/agent/attachments/uploads",
        method="POST",
        data={"file": (BytesIO(b"hello"), "note.txt")},
    ):
        body, status = PublishedAttachmentUploadApi().post(_app(), _end_user())

    assert status == 201
    assert body["upload_id"] == "upload-a"
    runtime_request = upload.call_args.args[0]
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert upload.call_args.kwargs == {
        "filename": "note.txt",
        "media_type": "text/plain",
        "content": b"hello",
    }


def test_create_uses_authenticated_app_identity_and_published_role(app: Flask, monkeypatch) -> None:
    facade = Mock()
    facade.create_session.return_value = SessionSummary(session_id=SESSION_ID, config_identity=CONFIG)
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    api = PublishedSessionListApi()

    with app.test_request_context("/api/agent/sessions", method="POST"):
        body, status = api.post(_app(), _end_user())

    assert status == 201
    assert body["session_id"] == SESSION_ID
    runtime_request = facade.create_session.call_args.args[0]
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
            "client_message_id": "message-a",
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


def test_message_enters_shared_facade_with_published_request(app: Flask, monkeypatch) -> None:
    facade = Mock()
    facade.send.return_value = CommandAck(
        accepted=True,
        session_id=SESSION_ID,
        client_message_id="message-a",
    )
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": "message-a", "text": "hello", "attachments": []},
    ):
        body, status = api.post(_app(), _end_user(), SESSION_ID)

    assert status == 200
    assert body["accepted"] is True
    runtime_request, session_id, runtime_input = facade.send.call_args.args
    assert runtime_request.role is RuntimeRole.PUBLISHED
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert session_id == SESSION_ID
    assert runtime_input.text == "hello"


# --- runtime fault translation: fail-closed, existence not leaked ------------


def _facade_raising(exc: Exception, monkeypatch) -> Mock:
    facade = Mock()
    facade.create_session.side_effect = exc
    facade.send.side_effect = exc
    facade.get_session.side_effect = exc
    facade.list_sessions.side_effect = exc
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    return facade


def test_unpublished_and_unknown_agent_return_identical_404(app: Flask, monkeypatch) -> None:
    # Existence-leak regression anchor: an unpublished agent (AgentNotPublished) and
    # a nonexistent/unauthorized one (RuntimeTargetNotFound) must be indistinguishable
    # to the end user — same status, same body.
    from werkzeug.exceptions import NotFound

    from core.agent_sdk.application.session_runtime.errors import AgentNotPublished

    faults = []
    for exc in (AgentNotPublished("no published config"), RuntimeTargetNotFound("agent not found")):
        _facade_raising(exc, monkeypatch)
        api = PublishedSessionListApi()
        with app.test_request_context("/api/agent/sessions", method="POST"):
            with pytest.raises(NotFound) as exc_info:
                api.post(_app(), _end_user())
        faults.append((exc_info.value.code, exc_info.value.description))

    assert faults[0] == faults[1]
    assert faults[0] == (404, "Agent not found")


def test_instance_initializing_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceInitializingHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceInitializing

    _facade_raising(InstanceInitializing("provisioning"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": "message-a", "text": "hello"},
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_instance_maintenance_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceMaintenanceHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceMaintenance

    _facade_raising(InstanceMaintenance("maintenance"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": "message-a", "text": "hello"},
    ):
        with pytest.raises(AppInstanceMaintenanceHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_instance_unavailable_maps_to_409(app: Flask, monkeypatch) -> None:
    from controllers.web.error import AppInstanceUnavailableHTTPError
    from core.agent_sdk.application.session_runtime.errors import InstanceUnavailable

    _facade_raising(InstanceUnavailable("node down"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": "message-a", "text": "hello"},
    ):
        with pytest.raises(AppInstanceUnavailableHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)


def test_unsupported_attachment_maps_to_422(app: Flask, monkeypatch) -> None:
    from controllers.web.error import UnsupportedAttachmentHTTPError
    from core.agent_sdk.application.session_runtime.errors import UnsupportedAttachment

    _facade_raising(UnsupportedAttachment("no attachments"), monkeypatch)
    api = PublishedSessionMessagesApi()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/messages",
        method="POST",
        json={"client_message_id": "message-a", "text": "hello"},
    ):
        with pytest.raises(UnsupportedAttachmentHTTPError):
            api.post(_app(), _end_user(), SESSION_ID)

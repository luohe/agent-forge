from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from pydantic import ValidationError

from controllers.web import web_ns
from controllers.web.agent_sessions import PublishedSessionListApi, PublishedSessionMessagesApi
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


def test_published_transport_is_not_registered() -> None:
    resources = {route.resource for route in web_ns.resources}
    assert PublishedSessionListApi not in resources
    assert PublishedSessionMessagesApi not in resources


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
    facade = Mock()
    monkeypatch.setattr("controllers.web.agent_sessions.build_runtime_facade", Mock(return_value=facade))
    api = PublishedSessionListApi()

    with app.test_request_context("/api/agent/sessions", method="POST"):
        with pytest.raises(RuntimeTargetNotFound):
            api.post(
                _app(),
                SimpleNamespace(id="end-user-a", tenant_id="tenant-b"),
            )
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

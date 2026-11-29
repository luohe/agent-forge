from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from flask import Flask
from pydantic import ValidationError

from controllers.service_api.app import completion
from controllers.service_api.app.completion import AgentChatRequestPayload, ChatApi
from models.model import AppMode


def test_agent_payload_defaults_to_streaming_accepts_inputs_and_rejects_legacy_ids() -> None:
    payload = AgentChatRequestPayload.model_validate({"inputs": {}, "query": "hi", "user": "caller"})
    assert payload.inputs == {}
    assert payload.response_mode == "streaming"

    for field in ("conversation_id", "task_id", "workflow_id"):
        with pytest.raises(ValidationError):
            AgentChatRequestPayload.model_validate({"query": "hi", "user": "caller", field: "legacy"})


def test_agent_blocking_uses_runtime_service_not_legacy_generator(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    service = Mock()
    service.create_session.return_value = str(uuid4())
    service.run_blocking.return_value = {"event": "message_end"}
    lease = Mock()
    monkeypatch.setattr(completion, "build_agent_service", lambda: service)
    monkeypatch.setattr(completion.AppInvocationGuardrail, "acquire", lambda _app: lease)

    app_model = SimpleNamespace(id="app-1", tenant_id="tenant-1", mode=AppMode.AGENT, max_active_requests=0)
    end_user = SimpleNamespace(id="end-user-1", tenant_id="tenant-1")
    handler = unwrap(ChatApi().post)
    with app.test_request_context(
        "/chat-messages",
        method="POST",
        json={"query": "hi", "user": "caller", "response_mode": "blocking"},
        headers={"X-Session-Key": "external-conversation-a"},
    ):
        result = handler(ChatApi(), app_model=app_model, end_user=end_user)

    assert result == {"event": "message_end"}
    runtime_request = service.run_blocking.call_args.args[0]
    assert runtime_request.role.value == "published"
    assert runtime_request.principal.actor_type == "service_end_user"
    assert runtime_request.principal.authenticated_app_id == "app-1"
    assert service.run_blocking.call_args.kwargs["session_key"] == "external-conversation-a"


def test_non_agent_mode_is_rejected(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    service = Mock()
    monkeypatch.setattr(completion, "build_agent_service", lambda: service)

    app_model = SimpleNamespace(id="app-1", tenant_id="tenant-1", mode=AppMode.CHAT, max_active_requests=0)
    end_user = SimpleNamespace(id="end-user-1", tenant_id="tenant-1")
    handler = unwrap(ChatApi().post)

    with app.test_request_context(
        "/chat-messages",
        method="POST",
        json={"query": "hi", "user": "caller"},
    ):
        with pytest.raises(completion.NotChatAppError):
            handler(ChatApi(), app_model=app_model, end_user=end_user)

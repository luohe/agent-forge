"""Tests for the internal Node → console endpoints (agent-node-db-decouple).

Authentication is the shared CONTROL_TOKEN Bearer; success paths stub the
registration service so no DB is touched.
"""

from __future__ import annotations

from contextlib import contextmanager
from inspect import unwrap
from unittest.mock import Mock

import pytest
from flask import Flask

from controllers.console.agent.agent_nodes import AgentNodeRegisterApi, node_control_token_required

TOKEN = "control-token-value"


@pytest.fixture
def _token(monkeypatch) -> None:
    monkeypatch.setattr("controllers.console.agent.agent_nodes.dify_config.AGENT_NODE_CONTROL_TOKEN", TOKEN)


@pytest.fixture
def register_service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.agent_nodes.register_node", service)

    @contextmanager
    def fake_session():
        session = Mock()
        yield session

    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.session_factory.create_session", Mock(side_effect=fake_session)
    )
    return service


def _register_request(app: Flask, payload=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/register",
        method="POST",
        json=payload,
        headers=headers or {},
    )


@pytest.mark.usefixtures("_token")
def test_control_token_rejects_missing_token(app: Flask) -> None:
    @node_control_token_required
    def view():
        return ("ok", 200)

    with _register_request(app, {}):
        body, status = view()

    assert status == 401
    assert body["type"] == "error"
    assert body["error"]["type"] == "unauthorized"


@pytest.mark.usefixtures("_token")
def test_control_token_rejects_wrong_token(app: Flask) -> None:
    @node_control_token_required
    def view():
        return ("ok", 200)

    with _register_request(app, {}, headers={"Authorization": f"Bearer {TOKEN}-tampered"}):
        _, status = view()

    assert status == 401


@pytest.mark.usefixtures("_token")
def test_control_token_rejects_empty_command(app: Flask) -> None:
    # No configured token: the surface must stay closed even with a Bearer header.
    from controllers.console.agent import agent_nodes as module

    original = module.dify_config.AGENT_NODE_CONTROL_TOKEN
    module.dify_config.AGENT_NODE_CONTROL_TOKEN = ""
    try:

        @node_control_token_required
        def view():
            return ("ok", 200)

        with _register_request(app, {}, headers={"Authorization": "Bearer x"}):
            _, status = view()
    finally:
        module.dify_config.AGENT_NODE_CONTROL_TOKEN = original
    assert status == 401


@pytest.mark.usefixtures("_token", "register_service")
@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"node_id": "", "internal_url": "http://10.0.0.1:8100"},
        {"node_id": "node-a"},
        {"node_id": "node-a", "internal_url": 42},
    ],
)
def test_register_rejects_invalid_payload(app: Flask, payload) -> None:
    api = AgentNodeRegisterApi()
    with _register_request(app, payload, headers={"Authorization": f"Bearer {TOKEN}"}):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_register_request"


@pytest.mark.usefixtures("_token")
def test_register_success_calls_service_and_returns_204(app: Flask, register_service: Mock) -> None:
    api = AgentNodeRegisterApi()
    with _register_request(
        app,
        {"node_id": "node-a", "internal_url": "http://10.0.0.1:8100"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    ):
        body, status = unwrap(api.post)(api)

    assert status == 204
    assert body == ""
    assert register_service.call_count == 1
    kwargs = register_service.call_args.kwargs
    assert kwargs == {"node_id": "node-a", "internal_url": "http://10.0.0.1:8100"}

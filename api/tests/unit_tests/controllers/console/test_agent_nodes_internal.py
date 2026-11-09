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

from controllers.console.agent.agent_nodes import AgentNodeBindingApi, AgentNodeRegisterApi, node_control_token_required
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.contracts import ProviderCredential
from services.agent_node_binding_service import BindingUnavailableError, RuntimeBinding

TOKEN = "control-token-value"


@pytest.fixture
def _token(monkeypatch) -> None:
    monkeypatch.setattr("controllers.console.agent.agent_nodes.dify_config.AGENT_NODE_CONTROL_TOKEN", TOKEN)


@pytest.fixture
def _session(monkeypatch) -> None:
    @contextmanager
    def fake_session():
        session = Mock()
        yield session

    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.session_factory.create_session", Mock(side_effect=fake_session)
    )


@pytest.fixture
def register_service(monkeypatch, _session) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.agent_nodes.register_node", service)
    return service


@pytest.fixture
def binding_service(monkeypatch, _session) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.agent_nodes.resolve_binding", service)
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
    assert kwargs["node_id"] == "node-a"
    assert kwargs["internal_url"] == "http://10.0.0.1:8100"
    assert kwargs["index"] is not None  # ADR-3 reverse index drives the restart sweep


def _binding_request(app: Flask, query_string=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/bindings/inst-1",
        method="GET",
        query_string=query_string or {},
        headers=headers or {},
    )


def _auth_headers() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


@pytest.mark.usefixtures("_token", "binding_service")
@pytest.mark.parametrize(
    "query_string",
    [
        {},
        {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview"},
        {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview", "generation": "seven"},
        {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview", "generation": "-1"},
        {"node_id": "", "app_id": "app-1", "runtime_role": "preview", "generation": "7"},
    ],
)
def test_bindings_rejects_invalid_query(app: Flask, binding_service: Mock, query_string) -> None:
    api = AgentNodeBindingApi()
    with _binding_request(app, query_string, headers=_auth_headers()):
        body, status = unwrap(api.get)(api, instance_id="inst-1")

    assert status == 400
    assert body["error"]["type"] == "invalid_binding_request"
    binding_service.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_bindings_maps_unavailable_to_404(app: Flask, binding_service: Mock) -> None:
    binding_service.side_effect = BindingUnavailableError("stale")
    api = AgentNodeBindingApi()
    query = {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview", "generation": "7"}
    with _binding_request(app, query, headers=_auth_headers()):
        body, status = unwrap(api.get)(api, instance_id="inst-1")

    assert status == 404
    assert body["error"]["type"] == "runtime_model_unavailable"


@pytest.mark.usefixtures("_token")
def test_bindings_returns_full_binding_payload(app: Flask, binding_service: Mock) -> None:
    binding_service.return_value = RuntimeBinding(
        tenant_id="tenant-1",
        app_id="app-1",
        agent_id="agent-1",
        runtime_role=RuntimeRole.PREVIEW,
        instance_id="inst-1",
        generation=7,
        snapshot_id="snapshot-1",
        snapshot_fingerprint="fingerprint",
        provider="langgenius/anthropic/anthropic",
        model="claude-sonnet-4",
        credential_type="provider",
        credential_ref="cred-1",
        credential=ProviderCredential(api_key="sk-live", litellm_provider="anthropic", api_base="https://gw.example"),
    )
    api = AgentNodeBindingApi()
    query = {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview", "generation": "7"}
    with _binding_request(app, query, headers=_auth_headers()):
        body, status = unwrap(api.get)(api, instance_id="inst-1")

    assert status == 200
    assert body["generation"] == 7
    assert body["runtime_role"] == "preview"
    assert body["instance_id"] == "inst-1"
    assert body["credential"] == {
        "api_key": "sk-live",
        "litellm_provider": "anthropic",
        "api_base": "https://gw.example",
    }
    kwargs = binding_service.call_args.kwargs
    assert kwargs == {
        "instance_id": "inst-1",
        "node_id": "node-a",
        "app_id": "app-1",
        "runtime_role": "preview",
        "generation": 7,
    }


@pytest.mark.usefixtures("_token", "binding_service")
def test_bindings_rejects_missing_token(app: Flask) -> None:
    # Call the fully-decorated view (unwrap() would strip the auth layer too).
    api = AgentNodeBindingApi()
    query = {"node_id": "node-a", "app_id": "app-1", "runtime_role": "preview", "generation": "7"}
    with _binding_request(app, query):
        _, status = api.get(instance_id="inst-1")

    assert status == 401

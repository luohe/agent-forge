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

from controllers.console.agent.agent_nodes import (
    AgentNodeBackupTargetsApi,
    AgentNodeBindingApi,
    AgentNodeEmbeddingWarmupApi,
    AgentNodeEventReportApi,
    AgentNodeRegisterApi,
    AgentNodeToolCallApi,
    node_control_token_required,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.contracts import ProviderCredential
from models.agent_app_instance import ServiceState
from services.agent_node_binding_service import BindingUnavailableError, RuntimeBinding
from services.agent_node_tool_call_service import NodeToolCallError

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
    service = Mock(return_value=(False, None))
    monkeypatch.setattr("controllers.console.agent.agent_nodes.register_physical_node", service)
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
        {"physical_node_id": "", "internal_url": "http://10.0.0.1:8100"},
        {"physical_node_id": "   ", "internal_url": "http://10.0.0.1:8100"},
        {"physical_node_id": "x" * 256, "internal_url": "http://10.0.0.1:8100"},
        {"physical_node_id": "phys-1"},
        {"physical_node_id": "phys-1", "internal_url": 42},
    ],
)
def test_register_rejects_invalid_payload(app: Flask, payload) -> None:
    api = AgentNodeRegisterApi()
    with _register_request(app, payload, headers={"Authorization": f"Bearer {TOKEN}"}):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_register_request"


@pytest.mark.usefixtures("_token")
def test_register_requires_auth(app: Flask, register_service: Mock) -> None:
    # Call the fully-decorated view (unwrap() would strip the auth layer too).
    api = AgentNodeRegisterApi()
    with _register_request(app, {"physical_node_id": "phys-1", "internal_url": "http://10.0.0.1:8100"}):
        _, status = api.post()

    assert status == 401
    register_service.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_register_unbound_returns_bound_false_and_calls_service(app: Flask, register_service: Mock) -> None:
    api = AgentNodeRegisterApi()
    with _register_request(
        app,
        {"physical_node_id": " phys-1 ", "internal_url": "http://10.0.0.1:8100"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    ):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"bound": False, "logical_node_id": None, "service_state": None, "platform_config": None}
    assert register_service.call_count == 1
    kwargs = register_service.call_args.kwargs
    assert kwargs["physical_node_id"] == "phys-1"
    assert kwargs["internal_url"] == "http://10.0.0.1:8100"
    assert kwargs["index"] is not None  # ADR-3 reverse index drives the restart sweep


@pytest.mark.usefixtures("_token")
def test_register_bound_returns_self_config_response(app: Flask, register_service: Mock) -> None:
    node = Mock(node_id="logical-a", service_state=ServiceState.SERVING)
    register_service.return_value = (True, node)
    api = AgentNodeRegisterApi()
    with _register_request(
        app,
        {"physical_node_id": "phys-1", "internal_url": "http://10.0.0.1:8100"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    ):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body["bound"] is True
    assert body["logical_node_id"] == "logical-a"
    assert body["service_state"] == "serving"
    _assert_platform_config_shape(body["platform_config"])


# ─────────────── self-config response shape (register) ───────────────


def _assert_platform_config_shape(config) -> None:
    assert set(config) == {
        "model_proxy_logical_model",
        "model_proxy_body_limit_bytes",
        "model_proxy_response_limit_bytes",
        "model_proxy_event_limit_bytes",
        "model_proxy_first_response_timeout_seconds",
        "model_proxy_stream_timeout_seconds",
        "ssrf_proxy_all_url",
        "ssrf_proxy_http_url",
        "ssrf_proxy_https_url",
        "workspace_file_max_bytes",
        "workspace_import_max_archive_bytes",
        "workspace_import_max_extracted_bytes",
        "workspace_import_max_files",
        "workspace_import_idle_seconds",
        "disk_min_free_gb",
        "app_default_layer_size",
        "workspace_backup_enabled",
        "workspace_backup_interval_seconds",
        "workspace_backup_retain_count",
        "workspace_backup_retention_days",
        "workspace_backup_max_bytes",
        "storage_type",
        "oss_bucket_name",
        "oss_access_key",
        "oss_secret_key",
        "oss_region",
        "oss_endpoint",
        "oss_path",
    }
    assert config["model_proxy_logical_model"] == "agentforge-model"
    assert isinstance(config["workspace_file_max_bytes"], int)


def _binding_request(app: Flask, query_string=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/bindings/inst-1",
        method="GET",
        query_string=query_string or {},
        headers=headers or {},
    )


def _auth_headers() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


# ─────────────── backup-targets (fix #2 只备份存活) ───────────────


def _backup_targets_request(app: Flask, query_string=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/backup-targets",
        method="GET",
        query_string=query_string or {},
        headers=headers or {},
    )


@pytest.mark.usefixtures("_token")
def test_backup_targets_requires_auth(app: Flask) -> None:
    api = AgentNodeBackupTargetsApi()
    with _backup_targets_request(app, {"physical_node_id": "phys-1"}):
        _, status = api.get()
    assert status == 401


@pytest.mark.usefixtures("_token")
def test_backup_targets_unbound_returns_empty(app: Flask, monkeypatch) -> None:
    @contextmanager
    def fake_session():
        yield Mock()

    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.session_factory.create_session", Mock(side_effect=fake_session)
    )
    resolver = Mock(return_value=None)
    monkeypatch.setattr("controllers.console.agent.agent_nodes.resolve_node_binding", resolver)
    api = AgentNodeBackupTargetsApi()
    with _backup_targets_request(app, {"physical_node_id": "phys-1"}, headers=_auth_headers()):
        body, status = unwrap(api.get)(api)

    assert status == 200
    assert body == {"items": []}
    resolver.assert_called_once()


@pytest.mark.usefixtures("_token")
def test_backup_targets_returns_live_app_roles(app: Flask, monkeypatch) -> None:
    session = Mock()

    @contextmanager
    def fake_session():
        yield session

    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.session_factory.create_session", Mock(side_effect=fake_session)
    )
    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.resolve_node_binding", Mock(return_value=Mock(node_id="logical-a"))
    )
    session.scalars.return_value.all.return_value = [
        Mock(app_id="app-1", runtime_role=RuntimeRole.PREVIEW),
        Mock(app_id="app-1", runtime_role=RuntimeRole.PUBLISHED),
        Mock(app_id="app-2", runtime_role=RuntimeRole.PREVIEW),
    ]
    api = AgentNodeBackupTargetsApi()
    with _backup_targets_request(app, {"physical_node_id": "phys-1"}, headers=_auth_headers()):
        body, status = unwrap(api.get)(api)

    assert status == 200
    assert body == {
        "items": [
            {"app_id": "app-1", "role": "preview"},
            {"app_id": "app-1", "role": "published"},
            {"app_id": "app-2", "role": "preview"},
        ]
    }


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
        # agent-model-config ADR-3：新字段 non-breaking，旧凭据路径恒 null，Node 按 None 处理。
        "extra_headers": None,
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


# ─────────────── Phase 3.2: tool-calls relay endpoint ───────────────


@pytest.fixture
def tool_call_service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.agent_nodes.execute_node_tool_call", service)
    return service


def _tool_call_request(app: Flask, payload=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/tool-calls",
        method="POST",
        json=payload,
        headers=headers or {},
    )


_TOOL_CALL_PAYLOAD = {
    "app_id": "app-1",
    "runtime_role": "preview",
    "provider_type": "builtin",
    "provider_id": "provider-a",
    "tool_name": "tool-a",
    "tool_parameters": {"q": "hi"},
    "session_id": "s1",
    "instance_id": "inst-1",
    "generation": 3,
    "actor_type": "account",
    "actor_id": "user-1",
    "sets": [],
}


@pytest.mark.usefixtures("_token", "tool_call_service")
@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {**_TOOL_CALL_PAYLOAD, "app_id": ""},
        {**_TOOL_CALL_PAYLOAD, "runtime_role": "other"},
        {**_TOOL_CALL_PAYLOAD, "tool_parameters": "not-a-dict"},
        {**_TOOL_CALL_PAYLOAD, "generation": -1},
        {**_TOOL_CALL_PAYLOAD, "generation": "seven"},
        {**_TOOL_CALL_PAYLOAD, "session_id": 42},
        {**_TOOL_CALL_PAYLOAD, "conversation_key": 42},
        {**_TOOL_CALL_PAYLOAD, "actor_type": "ghost"},
        {**_TOOL_CALL_PAYLOAD, "actor_type": "account", "actor_id": None},
        {**_TOOL_CALL_PAYLOAD, "sets": "not-a-list"},
    ],
)
def test_tool_calls_rejects_invalid_payload(app: Flask, tool_call_service: Mock, payload) -> None:
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_tool_call_request"
    tool_call_service.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_tool_calls_requires_auth(app: Flask, tool_call_service: Mock) -> None:
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, dict(_TOOL_CALL_PAYLOAD)):
        _, status = api.post()

    assert status == 401
    tool_call_service.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_tool_calls_maps_service_error_to_status_and_code(app: Flask, tool_call_service: Mock) -> None:
    tool_call_service.side_effect = NodeToolCallError("stale_runtime_instance", 409)
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, dict(_TOOL_CALL_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 409
    assert body["error"]["type"] == "stale_runtime_instance"


@pytest.mark.usefixtures("_token")
def test_tool_calls_returns_result_and_passes_parsed_kwargs(app: Flask, tool_call_service: Mock) -> None:
    tool_call_service.return_value = {"content": [{"type": "text", "text": "done"}]}
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, dict(_TOOL_CALL_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"content": [{"type": "text", "text": "done"}]}
    kwargs = tool_call_service.call_args.kwargs
    assert kwargs == {
        "app_id": "app-1",
        "provider_type": "builtin",
        "provider_id": "provider-a",
        "tool_name": "tool-a",
        "credential_ref_id": None,
        "tool_parameters": {"q": "hi"},
        "sets": [],
        "session_id": "s1",
        "conversation_key": None,
        "actor": ("account", "user-1"),
        "instance_id": "inst-1",
        "generation": 3,
        "runtime_role": "preview",
        "tool_use_id": None,
    }


@pytest.mark.usefixtures("_token")
def test_tool_calls_forwards_conversation_key_separately_from_session_id(app: Flask, tool_call_service: Mock) -> None:
    tool_call_service.return_value = {"content": []}
    api = AgentNodeToolCallApi()
    payload = {**_TOOL_CALL_PAYLOAD, "conversation_key": "browser-key-a"}
    with _tool_call_request(app, payload, headers=_auth_headers()):
        _, status = unwrap(api.post)(api)

    assert status == 200
    assert tool_call_service.call_args.kwargs["session_id"] == "s1"
    assert tool_call_service.call_args.kwargs["conversation_key"] == "browser-key-a"


@pytest.mark.usefixtures("_token")
def test_tool_calls_defaults_actor_to_none_when_absent(app: Flask, tool_call_service: Mock) -> None:
    tool_call_service.return_value = {"content": []}
    payload = {key: value for key, value in _TOOL_CALL_PAYLOAD.items() if key not in {"actor_type", "actor_id"}}
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert tool_call_service.call_args.kwargs["actor"] is None


@pytest.mark.usefixtures("_token")
@pytest.mark.parametrize("tool_use_id", ["", "toolu_01", "x" * 256, "bad\x00id", 1])
def test_tool_calls_forwards_tool_use_id_without_rejecting_the_call(
    app: Flask, tool_call_service: Mock, tool_use_id
) -> None:
    tool_call_service.return_value = {"content": [{"type": "text", "text": "done"}]}
    payload = {**_TOOL_CALL_PAYLOAD, "tool_use_id": tool_use_id}
    api = AgentNodeToolCallApi()
    with _tool_call_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"content": [{"type": "text", "text": "done"}]}
    assert tool_call_service.call_args.kwargs["tool_use_id"] == tool_use_id


# ─────────────── Phase 3.2: embedding-warmup endpoint ───────────────


@pytest.fixture
def warmup_fn(monkeypatch) -> Mock:
    fn = Mock()
    monkeypatch.setattr("core.rag.embedding.query_embedding_warmup.warm_app_user_query_embeddings", fn)
    return fn


def _warmup_request(app: Flask, payload=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/embedding-warmup",
        method="POST",
        json=payload,
        headers=headers or {},
    )


@pytest.mark.usefixtures("_token")
@pytest.mark.parametrize("payload", [None, {}, {"app_id": ""}, {"app_id": 42}])
def test_embedding_warmup_rejects_invalid_payload(app: Flask, warmup_fn: Mock, payload) -> None:
    api = AgentNodeEmbeddingWarmupApi()
    with _warmup_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_warmup_request"
    warmup_fn.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_embedding_warmup_requires_auth(app: Flask, warmup_fn: Mock) -> None:
    api = AgentNodeEmbeddingWarmupApi()
    with _warmup_request(app, {"app_id": "app-1"}):
        _, status = api.post()

    assert status == 401
    warmup_fn.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_embedding_warmup_success_is_204(app: Flask, warmup_fn: Mock) -> None:
    api = AgentNodeEmbeddingWarmupApi()
    with _warmup_request(app, {"app_id": "app-1"}, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 204
    warmup_fn.assert_called_once_with("app-1")


# ─────────────── agent-node-placement: operator node list ───────────────


@pytest.fixture
def placement_binding_service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr("controllers.console.agent.agent_nodes.AgentAppNodeBindingService", lambda session: service)
    return service


def _node_list_request(app: Flask):
    return app.test_request_context("/agent-nodes", method="GET")


def test_agent_node_list_returns_placement_views(app: Flask, placement_binding_service: Mock) -> None:
    from services.agent_app_node_binding_service import NodePlacementView

    placement_binding_service.list_visible_nodes.return_value = [
        NodePlacementView(
            node_id="node-a",
            display_name="生产机-A",
            online=True,
            heartbeat_alive=True,
            remaining_slots=3,
            disk_free_gb=82.5,
        ),
        NodePlacementView(
            node_id="node-b",
            display_name="node-b",
            online=False,
            heartbeat_alive=False,
            remaining_slots=None,
            disk_free_gb=None,
        ),
    ]
    from controllers.console.agent.agent_nodes import AgentNodeListApi

    api = AgentNodeListApi()
    current_user = Mock(current_tenant_id="tenant-1")
    with _node_list_request(app):
        body, status = unwrap(api.get)(api, current_user=current_user)

    assert status == 200
    assert body["nodes"][0] == {
        "node_id": "node-a",
        "display_name": "生产机-A",
        "online": True,
        "heartbeat_alive": True,
        "remaining_slots": 3,
        "disk_free_gb": 82.5,
    }
    assert body["nodes"][1]["remaining_slots"] is None
    assert body["nodes"][1]["disk_free_gb"] is None
    # Threshold mirrors the backend guard so the selector disables consistently.
    assert body["disk_min_free_gb"] == 5.0
    # internal_url must never leak to the operator surface
    assert "internal_url" not in body["nodes"][0]
    placement_binding_service.list_visible_nodes.assert_called_once_with("tenant-1")


# ─────────────── Phase D: app event-report landing endpoint ───────────────


@pytest.fixture
def event_report_facade(monkeypatch) -> Mock:
    facade = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.agent_nodes.build_agent_session_management_facade",
        Mock(return_value=facade),
    )
    return facade


@pytest.fixture
def resolve_tenant(monkeypatch, _session) -> Mock:
    fn = Mock(return_value="tenant-1")
    monkeypatch.setattr("controllers.console.agent.agent_nodes.resolve_tenant_id_from_app", fn)
    return fn


def _event_report_request(app: Flask, payload=None, headers: dict | None = None):
    return app.test_request_context(
        "/agent-nodes/event-report",
        method="POST",
        json=payload,
        headers=headers or {},
    )


_EVENT_REPORT_PAYLOAD = {
    "v": 1,
    "type": "session_run_state_changed",
    "app_id": "app-1",
    "tenant_id": "tenant-1",
    "role": "preview",
    "session_id": "s1",
    "seq": 7,
    "ts": "2026-11-17T00:00:00Z",
}


@pytest.mark.usefixtures("_token")
def test_event_report_applies_mark_unread_with_resolved_tenant(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock
) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(app, dict(_EVENT_REPORT_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"completed": True}
    scope, session_id = event_report_facade.mark_unread_after_run.call_args.args
    assert session_id == "s1"
    assert scope.tenant_id == "tenant-1"
    assert scope.app_id == "app-1"
    assert scope.runtime_role == RuntimeRole.PREVIEW


@pytest.mark.usefixtures("_token")
def test_event_report_applies_ride_along_auto_title(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock
) -> None:
    api = AgentNodeEventReportApi()
    payload = {**_EVENT_REPORT_PAYLOAD, "auto_title": "SDK 生成的总结"}
    with _event_report_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    scope, session_id, auto_title = event_report_facade.sync_auto_title.call_args.args
    assert auto_title == "SDK 生成的总结"
    assert session_id == "s1"
    assert scope.tenant_id == "tenant-1"
    assert scope.app_id == "app-1"
    assert scope.runtime_role == RuntimeRole.PREVIEW


@pytest.mark.usefixtures("_token")
def test_event_report_skips_auto_title_sync_when_absent(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock
) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(app, dict(_EVENT_REPORT_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    event_report_facade.mark_unread_after_run.assert_called_once()
    event_report_facade.sync_auto_title.assert_not_called()


@pytest.mark.usefixtures("_token")
@pytest.mark.parametrize("auto_title", ["   ", 42, None])
def test_event_report_ignores_blank_or_malformed_auto_title(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock, auto_title
) -> None:
    # A blank/non-string ride-along is ignored (never a 400): the unread mark
    # on the same uplink must not be blocked by a bad title.
    api = AgentNodeEventReportApi()
    payload = {**_EVENT_REPORT_PAYLOAD, "auto_title": auto_title}
    with _event_report_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    event_report_facade.mark_unread_after_run.assert_called_once()
    event_report_facade.sync_auto_title.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_event_report_resolves_tenant_when_event_tenant_missing(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock
) -> None:
    payload = {key: value for key, value in _EVENT_REPORT_PAYLOAD.items() if key != "tenant_id"}
    api = AgentNodeEventReportApi()
    with _event_report_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"completed": True}
    scope, session_id = event_report_facade.mark_unread_after_run.call_args.args
    assert scope.tenant_id == "tenant-1"
    assert session_id == "s1"


@pytest.mark.usefixtures("_token")
def test_event_report_treats_empty_string_tenant_as_missing(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock
) -> None:
    payload = {**_EVENT_REPORT_PAYLOAD, "tenant_id": ""}
    api = AgentNodeEventReportApi()
    with _event_report_request(app, payload, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    # Empty-string tenant is "absent", not a claimed tenant → resolve & proceed.
    assert status == 200
    assert body == {"completed": True}
    scope, session_id = event_report_facade.mark_unread_after_run.call_args.args
    assert scope.tenant_id == "tenant-1"
    assert session_id == "s1"


@pytest.mark.usefixtures("_token")
def test_event_report_maps_resolve_miss_to_409(app: Flask, event_report_facade: Mock, resolve_tenant: Mock) -> None:
    resolve_tenant.return_value = None
    api = AgentNodeEventReportApi()
    with _event_report_request(app, dict(_EVENT_REPORT_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 409
    assert body["error"]["type"] == "stale_runtime_instance"
    event_report_facade.mark_unread_after_run.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_event_report_drops_on_tenant_mismatch(app: Flask, event_report_facade: Mock, resolve_tenant: Mock) -> None:
    resolve_tenant.return_value = "tenant-2"  # event claims tenant-1 → mismatch
    api = AgentNodeEventReportApi()
    with _event_report_request(app, dict(_EVENT_REPORT_PAYLOAD), headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 409
    assert body["error"]["type"] == "stale_runtime_instance"
    event_report_facade.mark_unread_after_run.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_event_report_ignores_unknown_type(app: Flask, event_report_facade: Mock, resolve_tenant: Mock) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(
        app, {**_EVENT_REPORT_PAYLOAD, "type": "pending_interaction_changed"}, headers=_auth_headers()
    ):
        body, status = unwrap(api.post)(api)

    assert status == 200
    assert body == {"completed": True}
    resolve_tenant.assert_not_called()
    event_report_facade.mark_unread_after_run.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_event_report_requires_auth(app: Flask, event_report_facade: Mock) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(app, dict(_EVENT_REPORT_PAYLOAD)):
        _, status = api.post()

    assert status == 401
    event_report_facade.mark_unread_after_run.assert_not_called()


@pytest.mark.usefixtures("_token")
def test_event_report_rejects_non_dict_body(app: Flask, event_report_facade: Mock, resolve_tenant: Mock) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(app, None, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_event_report"
    resolve_tenant.assert_not_called()
    event_report_facade.mark_unread_after_run.assert_not_called()


@pytest.mark.usefixtures("_token")
@pytest.mark.parametrize(
    "overrides",
    [
        {"v": 2},
        {"v": "1"},
        {"type": ""},
        {"type": 7},
        {"app_id": ""},
        {"app_id": 42},
        {"role": "other"},
        {"session_id": None},
        {"session_id": 42},
        {"tenant_id": 42},
    ],
)
def test_event_report_rejects_invalid_envelope(
    app: Flask, event_report_facade: Mock, resolve_tenant: Mock, overrides: dict
) -> None:
    api = AgentNodeEventReportApi()
    with _event_report_request(app, {**_EVENT_REPORT_PAYLOAD, **overrides}, headers=_auth_headers()):
        body, status = unwrap(api.post)(api)

    assert status == 400
    assert body["error"]["type"] == "invalid_event_report"
    resolve_tenant.assert_not_called()
    event_report_facade.mark_unread_after_run.assert_not_called()

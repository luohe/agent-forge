"""Internal Node → console control-plane endpoints (agent-node-db-decouple).

These endpoints are authenticated by the shared ``AGENT_NODE_CONTROL_TOKEN``
Bearer token, not by console login state. They exist so the Agent Node no
longer connects to the control-plane database:

- ``POST /agent-nodes/register`` — physical node startup registration
  (agent-node-logical-binding §2): refreshes the bound logical row and sweeps
  stale live instances; returns the self-config response. Creates nothing when
  the physical node is unbound.
- ``GET /agent-nodes/self-config`` — physical node config-pull (same response
  shape as register): binding state + platform config.
- ``GET /agent-nodes/bindings/{instance_id}`` — runtime binding lazy-pull
  (ADR-2/ADR-4): sequential PK point queries + console-side credential decrypt,
  so the Node's model proxy never queries the DB.
- ``POST /agent-nodes/tool-calls`` — Phase 3.2: the Node relays one container
  tool call; the console executes it (tenant re-derivation, ToolManager,
  login-forward, knowledge retrieval) so the Node keeps no DB credentials.
- ``POST /agent-nodes/embedding-warmup`` — Phase 3.2: session-open user-query
  embedding warmup, previously triggered from the Node's ``_events`` handler.

Error bodies follow the Node model-proxy shape: ``{"type": "error", "error":
{"type": <code>, "message": <code>}}`` (interface contract:
docs/action/需求开发/05-接口与数据契约/agent-node-db-decouple-api.md).
"""

from __future__ import annotations

import logging
import secrets
from functools import wraps
from typing import Any

from flask import request
from flask_restx import Resource

from configs import dify_config
from controllers.common.schema import register_response_schema_models
from controllers.console import console_ns
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
from core.agent_sdk.application.session_management.contracts import SessionScope
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.login import login_required
from models import Account
from models.agent_app_instance import Node
from services.agent_app_node_binding_service import AgentAppNodeBindingService
from services.agent_node_binding_service import BindingUnavailableError, resolve_binding
from services.agent_node_registration_service import register_physical_node, resolve_node_binding
from services.agent_node_tool_call_service import (
    NodeToolCallError,
    execute_node_tool_call,
    resolve_tenant_id_from_app,
)
from services.agent_session_management_composition import build_agent_session_management_facade

logger = logging.getLogger(__name__)

ERROR_TYPE_FIELD = "type"
ERROR_MESSAGE_FIELD = "message"


def _error_response(code: str, status: int) -> tuple[dict[str, Any], int]:
    return ({"type": "error", "error": {"type": code, "message": code}}, status)


def node_control_token_required(view):
    """Authenticate Node → console calls with the shared CONTROL_TOKEN (constant time)."""

    @wraps(view)
    def wrapper(*args, **kwargs):
        token = dify_config.AGENT_NODE_CONTROL_TOKEN
        provided = request.headers.get("Authorization") or ""
        if not token or not secrets.compare_digest(provided.encode(), f"Bearer {token}".encode()):
            return _error_response("unauthorized", 401)
        return view(*args, **kwargs)

    return wrapper


class NodeRegisterPayloadValidator:
    """Minimal payload guard for the register endpoint; kept dependency-free.

    Registration only carries the physical identity and address
    (agent-node-logical-binding §2); per-node business config is control-plane
    CRUD, never node-reported.
    """

    @staticmethod
    def parse(body: Any) -> tuple[str, str]:
        if not isinstance(body, dict):
            raise ValueError("invalid_register_request")
        physical_node_id = body.get("physical_node_id")
        internal_url = body.get("internal_url")
        if not isinstance(physical_node_id, str) or not physical_node_id.strip() or len(physical_node_id) > 255:
            raise ValueError("invalid_register_request")
        if not isinstance(internal_url, str) or not internal_url.strip() or len(internal_url) > 255:
            raise ValueError("invalid_register_request")
        return (physical_node_id.strip(), internal_url.strip())


def _generation_arg(value: Any) -> int:
    try:
        generation = int(value)
    except (TypeError, ValueError):
        raise ValueError("invalid_binding_request") from None
    if generation < 0:
        raise ValueError("invalid_binding_request")
    return generation


@console_ns.route("/agent-nodes/bindings/<string:instance_id>")
class AgentNodeBindingApi(Resource):
    @console_ns.doc("get_agent_node_binding")
    @console_ns.doc(
        description=(
            "Runtime binding lazy-pull for the Node model proxy (internal, CONTROL_TOKEN Bearer). "
            "Point queries only; 404 when the owner chain is not current."
        )
    )
    @console_ns.response(200, "Current runtime binding (model + decrypted credential + fingerprint)")
    @console_ns.response(400, "Invalid binding request")
    @console_ns.response(401, "Invalid control token")
    @console_ns.response(404, "Owner chain is not current")
    @node_control_token_required
    def get(self, instance_id: str):
        """Resolve the current (instance_id, generation) binding via PK point queries."""
        args = request.args
        try:
            node_id = args["node_id"]
            app_id = args["app_id"]
            runtime_role = args["runtime_role"]
            generation = _generation_arg(args.get("generation"))
        except (KeyError, ValueError):
            return _error_response("invalid_binding_request", 400)
        if any(not value or len(value) > 255 for value in (node_id, app_id, runtime_role, instance_id)):
            return _error_response("invalid_binding_request", 400)

        with session_factory.create_session() as session:
            try:
                binding = resolve_binding(
                    session,
                    instance_id=instance_id,
                    node_id=node_id,
                    app_id=app_id,
                    runtime_role=runtime_role,
                    generation=generation,
                )
            except BindingUnavailableError:
                return _error_response("runtime_model_unavailable", 404)
        return (
            {
                "generation": binding.generation,
                "runtime_role": binding.runtime_role.value,
                "tenant_id": binding.tenant_id,
                "app_id": binding.app_id,
                "agent_id": binding.agent_id,
                "instance_id": binding.instance_id,
                "snapshot_id": binding.snapshot_id,
                "snapshot_fingerprint": binding.snapshot_fingerprint,
                "provider": binding.provider,
                "model": binding.model,
                "credential_type": binding.credential_type,
                "credential_ref": binding.credential_ref,
                "credential": {
                    "api_key": binding.credential.api_key,
                    "litellm_provider": binding.credential.litellm_provider,
                    "api_base": binding.credential.api_base,
                    # agent-model-config ADR-3：non-breaking 新增。旧路径凭据恒为 null，
                    # Node 侧 _parse_credential 对缺省/null 均按 None 处理。
                    "extra_headers": binding.credential.extra_headers,
                },
            },
            200,
        )


_TOOL_CALL_ACTOR_TYPES = frozenset({"account", "end_user", "service_end_user"})


class NodeToolCallPayloadValidator:
    """Payload guard for the relayed tool-call endpoint; kept dependency-free."""

    @staticmethod
    def parse(body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("invalid_tool_call_request")
        app_id = body.get("app_id")
        runtime_role = body.get("runtime_role")
        provider_type = body.get("provider_type")
        provider_id = body.get("provider_id")
        tool_name = body.get("tool_name")
        tool_parameters = body.get("tool_parameters")
        for value in (app_id, runtime_role, provider_type, provider_id, tool_name):
            if not isinstance(value, str) or not value or len(value) > 255:
                raise ValueError("invalid_tool_call_request")
        if runtime_role not in {"preview", "published"}:
            raise ValueError("invalid_tool_call_request")
        if not isinstance(tool_parameters, dict):
            raise ValueError("invalid_tool_call_request")

        credential_ref_id = body.get("credential_ref_id")
        if credential_ref_id is not None and not isinstance(credential_ref_id, str):
            raise ValueError("invalid_tool_call_request")
        session_id = body.get("session_id")
        if session_id is not None and (not isinstance(session_id, str) or not session_id):
            raise ValueError("invalid_tool_call_request")
        instance_id = body.get("instance_id")
        if instance_id is not None and not isinstance(instance_id, str):
            raise ValueError("invalid_tool_call_request")
        generation = body.get("generation")
        if generation is not None and (not isinstance(generation, int) or generation < 0):
            raise ValueError("invalid_tool_call_request")
        sets = body.get("sets")
        if sets is not None and not isinstance(sets, list):
            raise ValueError("invalid_tool_call_request")

        actor_type = body.get("actor_type")
        actor_id = body.get("actor_id")
        if actor_type is None and actor_id is None:
            actor = None
        elif (
            isinstance(actor_type, str)
            and actor_type in _TOOL_CALL_ACTOR_TYPES
            and isinstance(actor_id, str)
            and actor_id
        ):
            actor = (actor_type, actor_id)
        else:
            raise ValueError("invalid_tool_call_request")

        return {
            "app_id": app_id,
            "provider_type": provider_type,
            "provider_id": provider_id,
            "tool_name": tool_name,
            "credential_ref_id": credential_ref_id,
            "tool_parameters": tool_parameters,
            "sets": sets or [],
            "session_id": session_id,
            "actor": actor,
            "instance_id": instance_id,
            "generation": generation,
        }


@console_ns.route("/agent-nodes/tool-calls")
class AgentNodeToolCallApi(Resource):
    @console_ns.doc("execute_agent_node_tool_call")
    @console_ns.doc(
        description=(
            "Node-relayed container tool call execution (internal, CONTROL_TOKEN Bearer). "
            "Tenant ownership is re-derived from the trusted apps row; the actor arrives "
            "from the Node's session-actor store, never from container-controlled fields."
        )
    )
    @console_ns.response(200, "Tool call result (SDK content shape)")
    @console_ns.response(400, "Invalid request / provider type / knowledge set / session actor")
    @console_ns.response(401, "Invalid control token")
    @console_ns.response(409, "Stale runtime instance (unknown app)")
    @node_control_token_required
    def post(self):
        """Execute one relayed Dify tool call and return the SDK content result."""
        try:
            kwargs = NodeToolCallPayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            return _error_response(str(error), 400)
        try:
            result = execute_node_tool_call(**kwargs)
        except NodeToolCallError as error:
            return _error_response(error.code, error.status)
        return (result, 200)


_SESSION_RUN_STATE_CHANGED = "session_run_state_changed"


class NodeEventReportPayloadValidator:
    """Envelope guard for the relayed app-event landing; kept dependency-free.

    The console never trusts ``tenant_id`` for ownership — it only accepts it as
    a defensive comparison value (ADR「事件 Envelope」/ contract §4.5). ``seq``
    and ``ts`` are pass-through observation fields and are not validated here.
    """

    @staticmethod
    def parse(body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("invalid_event_report")
        if body.get("v") != 1:
            raise ValueError("invalid_event_report")
        event_type = body.get("type")
        app_id = body.get("app_id")
        role = body.get("role")
        session_id = body.get("session_id")
        if not isinstance(event_type, str) or not event_type:
            raise ValueError("invalid_event_report")
        if not isinstance(app_id, str) or not app_id or len(app_id) > 255:
            raise ValueError("invalid_event_report")
        if role not in {"preview", "published"}:
            raise ValueError("invalid_event_report")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("invalid_event_report")
        tenant_id = body.get("tenant_id")
        if tenant_id is not None and not isinstance(tenant_id, str):
            raise ValueError("invalid_event_report")
        if tenant_id == "":
            # An empty string is a degenerate "absent", not a claimed tenant —
            # treat it as missing so resolve&proceed applies instead of a 409 drop.
            tenant_id = None
        auto_title = body.get("auto_title")
        if isinstance(auto_title, str):
            auto_title = auto_title.strip() or None
        else:
            # Ride-along field: a malformed value is ignored, never a 400 — the
            # unread mark on this uplink must not be blocked by a bad title.
            auto_title = None
        return {
            "type": event_type,
            "app_id": app_id,
            "tenant_id": tenant_id,
            "role": role,
            "session_id": session_id,
            "auto_title": auto_title,
        }


@console_ns.route("/agent-nodes/event-report")
class AgentNodeEventReportApi(Resource):
    @console_ns.doc("report_agent_node_app_event")
    @console_ns.doc(
        description=(
            "Node-relayed App runtime event landing (internal, CONTROL_TOKEN Bearer). "
            "Tenant ownership is re-derived from the trusted apps row; the event's "
            "tenant_id is only compared defensively (mismatch drops the event). "
            "Applies an idempotent mark_unread to the target session; an optional "
            "ride-along auto_title refreshes the SDK summary title (fail-soft)."
        )
    )
    @console_ns.response(200, "Event applied (idempotent mark_unread)")
    @console_ns.response(400, "Invalid event envelope")
    @console_ns.response(401, "Invalid control token")
    @console_ns.response(409, "Stale runtime instance (unknown app / tenant mismatch)")
    @node_control_token_required
    def post(self):
        """Apply one relayed App runtime event (idempotent unread flip)."""
        try:
            event = NodeEventReportPayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            return _error_response(str(error), 400)
        if event["type"] != _SESSION_RUN_STATE_CHANGED:
            # Unknown v1 type: no v1 consumer has a T2 state write for it (P3 adds
            # per-type handlers), so acknowledge without a mutation.
            return ({"completed": True}, 200)
        with session_factory.create_session() as session:
            resolved_tenant_id = resolve_tenant_id_from_app(session, event["app_id"])
            if resolved_tenant_id is None:
                return _error_response("stale_runtime_instance", 409)
            if event["tenant_id"] is not None and event["tenant_id"] != resolved_tenant_id:
                logger.warning(
                    "app event dropped on tenant mismatch: app=%s event_tenant=%s resolved=%s session=%s",
                    event["app_id"],
                    event["tenant_id"],
                    resolved_tenant_id,
                    event["session_id"],
                )
                return _error_response("stale_runtime_instance", 409)
        scope = SessionScope(
            tenant_id=resolved_tenant_id,
            app_id=event["app_id"],
            runtime_role=RuntimeRole(event["role"]),
        )
        facade = build_agent_session_management_facade()
        facade.mark_unread_after_run(scope, event["session_id"])
        if event["auto_title"] is not None:
            # Title-only ride-along from the Node (T2 uplink): never bumps
            # activity, never overwrites a user rename. Fail-soft — a title
            # fault must not fail the (already applied) unread landing.
            try:
                facade.sync_auto_title(scope, event["session_id"], event["auto_title"])
            except Exception:
                logger.warning(
                    "event-report auto_title sync failed app=%s session=%s",
                    event["app_id"],
                    event["session_id"],
                    exc_info=True,
                )
        return ({"completed": True}, 200)


@console_ns.route("/agent-nodes/embedding-warmup")
class AgentNodeEmbeddingWarmupApi(Resource):
    @console_ns.doc("warm_agent_node_embeddings")
    @console_ns.doc(
        description=(
            "Session-open user_query embedding warmup (internal, CONTROL_TOKEN Bearer). "
            "Previously triggered from the Node's events handler; synchronous so the "
            "warmed vectors land in Redis before the Runner's eager budget starts."
        )
    )
    @console_ns.response(204, "Warmup finished (failures stay local)")
    @console_ns.response(400, "Invalid warmup request")
    @console_ns.response(401, "Invalid control token")
    @node_control_token_required
    def post(self):
        """Warm the app's configured user_query embeddings (failures stay local)."""
        body = request.get_json(silent=True)
        app_id = body.get("app_id") if isinstance(body, dict) else None
        if not isinstance(app_id, str) or not app_id or len(app_id) > 255:
            return _error_response("invalid_warmup_request", 400)
        from core.rag.embedding.query_embedding_warmup import warm_app_user_query_embeddings

        warm_app_user_query_embeddings(app_id)
        return ("", 204)


@console_ns.route("/agent-nodes/register")
class AgentNodeRegisterApi(Resource):
    @console_ns.doc("register_agent_node")
    @console_ns.doc(
        description=(
            "Physical node registration fast-path (internal, CONTROL_TOKEN Bearer). "
            "Bound nodes get the same self-config response as GET /agent-nodes/self-config; "
            "unbound registration creates nothing."
        )
    )
    @console_ns.response(200, "Binding + platform config (self-config response shape)")
    @console_ns.response(400, "Invalid register request")
    @console_ns.response(401, "Invalid control token")
    @node_control_token_required
    def post(self):
        """Register the physical node and return its binding + platform config."""
        try:
            physical_node_id, internal_url = NodeRegisterPayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            return _error_response(str(error), 400)
        with session_factory.create_session() as session:
            _, node = register_physical_node(
                session,
                physical_node_id=physical_node_id,
                internal_url=internal_url,
                index=RedisNodeInstanceIndex(redis_client),
            )
            response = _build_self_config_response(node)
            session.commit()
        return (response, 200)


@console_ns.route("/agent-nodes/self-config")
class AgentNodeSelfConfigApi(Resource):
    @console_ns.doc("get_agent_node_self_config")
    @console_ns.doc(
        description=(
            "Physical node binding + platform config pull (internal, CONTROL_TOKEN Bearer). "
            "The only channel through which a physical node learns its logical binding."
        )
    )
    @console_ns.response(200, "Binding + platform config (bound or bound=false)")
    @console_ns.response(400, "Invalid config pull request")
    @console_ns.response(401, "Invalid control token")
    @node_control_token_required
    def get(self):
        """Resolve the physical node's binding and return its config snapshot."""
        physical_node_id = request.args.get("physical_node_id")
        if not isinstance(physical_node_id, str) or not physical_node_id or len(physical_node_id) > 255:
            return _error_response("invalid_config_pull_request", 400)
        with session_factory.create_session() as session:
            node = resolve_node_binding(session, physical_node_id=physical_node_id)
        return (_build_self_config_response(node), 200)


def _url_or_none(value: Any) -> str | None:
    return str(value) if value else None


def _build_platform_config() -> dict[str, Any]:
    """Platform-level config for bound nodes, read from console-side dify_config."""
    return {
        "model_proxy_logical_model": dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL,
        "model_proxy_body_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES,
        "model_proxy_response_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES,
        "model_proxy_event_limit_bytes": dify_config.AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES,
        "model_proxy_first_response_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS,
        "model_proxy_stream_timeout_seconds": dify_config.AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS,
        "ssrf_proxy_all_url": dify_config.SSRF_PROXY_ALL_URL,
        "ssrf_proxy_http_url": dify_config.SSRF_PROXY_HTTP_URL,
        "ssrf_proxy_https_url": dify_config.SSRF_PROXY_HTTPS_URL,
        "plugin_daemon_url": _url_or_none(dify_config.PLUGIN_DAEMON_URL),
        "plugin_daemon_key": dify_config.PLUGIN_DAEMON_KEY,
        "plugin_daemon_timeout": dify_config.PLUGIN_DAEMON_TIMEOUT,
        "workspace_file_max_bytes": dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
        "app_default_layer_size": dify_config.AGENT_APP_DEFAULT_LAYER_SIZE,
    }


def _build_self_config_response(node: Node | None) -> dict[str, Any]:
    if node is None:
        return {"bound": False}
    return {
        "bound": True,
        "logical_node_id": node.node_id,
        "service_state": node.service_state.value,
        "platform_config": _build_platform_config(),
    }


class AgentNodePlacementItem(ResponseModel):
    """One node's placement status for the creation-time selector (FR-2).

    ``internal_url`` is deliberately absent — the node selector is an operator
    UI and the node's network address is control-plane internal.
    """

    node_id: str
    display_name: str
    online: bool
    heartbeat_alive: bool
    remaining_slots: int | None = None  # None = unlimited
    disk_free_gb: float | None = None  # None = no Redis watermark readable


class AgentNodeListResponse(ResponseModel):
    nodes: list[AgentNodePlacementItem]
    # Same threshold the creation path enforces, mirrored so the selector can
    # disable options consistently with the backend guard.
    disk_min_free_gb: float = 5.0


register_response_schema_models(console_ns, AgentNodePlacementItem, AgentNodeListResponse)


@console_ns.route("/agent-nodes")
class AgentNodeListApi(Resource):
    @console_ns.doc("list_agent_nodes")
    @console_ns.doc(
        description=(
            "List Agent nodes visible to the current workspace with live placement "
            "status (operator UI for the creation-time node selector)"
        )
    )
    @console_ns.response(200, "Visible agent nodes", console_ns.models[AgentNodeListResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        # Login + initialization guarantees a current tenant; stay defensive so
        # the placement view degrades to "no visible nodes" rather than 500.
        tenant_id = current_user.current_tenant_id or ""
        with session_factory.create_session() as session:
            views = AgentAppNodeBindingService(session).list_visible_nodes(tenant_id)
        return (
            dump_response(
                AgentNodeListResponse,
                {
                    "nodes": [
                        {
                            "node_id": view.node_id,
                            "display_name": view.display_name,
                            "online": view.online,
                            "heartbeat_alive": view.heartbeat_alive,
                            "remaining_slots": view.remaining_slots,
                            "disk_free_gb": view.disk_free_gb,
                        }
                        for view in views
                    ],
                    "disk_min_free_gb": dify_config.AGENT_NODE_DISK_MIN_FREE_GB,
                },
            ),
            200,
        )

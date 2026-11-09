"""Internal Node → console control-plane endpoints (agent-node-db-decouple).

These endpoints are authenticated by the shared ``AGENT_NODE_CONTROL_TOKEN``
Bearer token, not by console login state. They exist so the Agent Node no
longer connects to the control-plane database:

- ``POST /agent-nodes/register`` — node startup registration (ADR-1), upserts
  the ``nodes`` row ONLINE and sweeps stale live instances in one transaction.
- ``GET /agent-nodes/bindings/{instance_id}`` — runtime binding lazy-pull
  (ADR-2/ADR-4): sequential PK point queries + console-side credential decrypt,
  so the Node's model proxy never queries the DB.

Error bodies follow the Node model-proxy shape: ``{"type": "error", "error":
{"type": <code>, "message": <code>}}`` (interface contract:
docs/action/需求开发/05-接口与数据契约/agent-node-db-decouple-api.md).
"""

from __future__ import annotations

import secrets
from functools import wraps
from typing import Any

from flask import request
from flask_restx import Resource

from configs import dify_config
from controllers.console import console_ns
from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from services.agent_node_binding_service import BindingUnavailableError, resolve_binding
from services.agent_node_registration_service import register_node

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
    """Minimal payload guard for the register endpoint; kept dependency-free."""

    @staticmethod
    def parse(body: Any) -> tuple[str, str]:
        if not isinstance(body, dict):
            raise ValueError("invalid_register_request")
        node_id = body.get("node_id")
        internal_url = body.get("internal_url")
        if not isinstance(node_id, str) or not node_id.strip() or len(node_id) > 255:
            raise ValueError("invalid_register_request")
        if not isinstance(internal_url, str) or not internal_url.strip() or len(internal_url) > 255:
            raise ValueError("invalid_register_request")
        return node_id.strip(), internal_url.strip()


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
                },
            },
            200,
        )


@console_ns.route("/agent-nodes/register")
class AgentNodeRegisterApi(Resource):
    @console_ns.doc("register_agent_node")
    @console_ns.doc(description="Agent Node startup registration (internal, CONTROL_TOKEN Bearer)")
    @console_ns.response(204, "Registered; stale live instances invalidated")
    @console_ns.response(400, "Invalid register request")
    @console_ns.response(401, "Invalid control token")
    @node_control_token_required
    def post(self):
        """Upsert the node ONLINE and mark its stale live instances UNAVAILABLE."""
        try:
            node_id, internal_url = NodeRegisterPayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            return _error_response(str(error), 400)
        with session_factory.create_session() as session:
            register_node(
                session,
                node_id=node_id,
                internal_url=internal_url,
                index=RedisNodeInstanceIndex(redis_client),
            )
            session.commit()
        return ("", 204)

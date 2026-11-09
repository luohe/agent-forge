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
from core.db.session_factory import session_factory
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
            register_node(session, node_id=node_id, internal_url=internal_url)
            session.commit()
        return ("", 204)

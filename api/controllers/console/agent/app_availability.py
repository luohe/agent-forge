"""App runtime availability probe (A 方案 A3): one seam for "may this app serve now?"

Every chat/preview/published surface needs to know whether an App's backing node is
offline before it lets the user in. This endpoint resolves it once —
``app → AgentAppNodeBinding → Node.service_state`` — and returns a small contract the
frontend can render as a maintenance banner. It deliberately leaks nothing about the
node (no id/url), only the availability answer.
"""

from __future__ import annotations

from flask_restx import Resource
from sqlalchemy import select

from controllers.common.schema import register_response_schema_models
from controllers.console import console_ns
from controllers.console.wraps import account_initialization_required, setup_required
from core.db.session_factory import session_factory
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.login import login_required
from models.agent import Agent
from models.agent_app_instance import AgentAppNodeBinding, Node, ServiceState


class AppRuntimeAvailabilityResponse(ResponseModel):
    available: bool
    reason: str | None = None


register_response_schema_models(console_ns, AppRuntimeAvailabilityResponse)


@console_ns.route("/agent/<string:agent_id>/preview/availability")
class AgentPreviewAvailabilityApi(Resource):
    @console_ns.doc(
        description=(
            "Agent 预览运行态可用性探测(A 方案 A3): chat/preview 前端做进入前检查; "
            "解析 agent → backing app → 绑定节点 → service_state, 只回 available/reason。"
        )
    )
    @console_ns.response(200, "Availability", console_ns.models[AppRuntimeAvailabilityResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    def get(self, agent_id: str):
        with session_factory.create_session() as session:
            agent = session.get(Agent, agent_id)
            if agent is None:
                payload: dict = {"available": False, "reason": "app_not_found"}
            else:
                runtime_app_id = agent.backing_app_id or agent.app_id
                binding = (
                    session.scalar(select(AgentAppNodeBinding).where(AgentAppNodeBinding.app_id == runtime_app_id))
                    if runtime_app_id
                    else None
                )
                if binding is None:
                    payload = {"available": False, "reason": "app_unbound"}
                else:
                    node = session.get(Node, binding.node_id)
                    if node is None or node.physical_node_id is None:
                        payload = {"available": False, "reason": "app_unbound"}
                    elif node.service_state != ServiceState.SERVING:
                        payload = {"available": False, "reason": "node_maintenance"}
                    else:
                        payload = {"available": True, "reason": None}
        return dump_response(AppRuntimeAvailabilityResponse, payload), 200

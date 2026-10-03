"""Legacy workflow-graph webhook trigger controller (stubbed).

The published ``/webhook`` and debug ``/webhook-debug`` routes executed the
workflow graph via ``WebhookService.trigger_workflow_execution``, which is now
stubbed. Their node-config sourcing (validation rules, response body and
status, debug pool keys) all depended on ``WorkflowWebhookTrigger.node_id`` —
a column dropped because AgentForge has no workflow graph.

Exit condition: webhook-trigger-agent rebuilds agent-mode request ingestion
(principal construction + env + audit), replacing these routes directly.
"""

from controllers.trigger import bp

_NOT_IMPLEMENTED_MESSAGE = (
    "Legacy webhook workflow execution removed; awaiting AgentForge runtime integration"
)


@bp.route("/webhook/<string:webhook_id>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def handle_webhook(webhook_id: str):
    """Legacy published webhook route (stub).

    Exit condition: replaced by the agent-mode webhook ingestion of
    webhook-trigger-agent.
    """
    raise NotImplementedError(_NOT_IMPLEMENTED_MESSAGE)


@bp.route("/webhook-debug/<string:webhook_id>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def handle_webhook_debug(webhook_id: str):
    """Legacy webhook debug route (stub).

    The Variable Inspector debug channel is superseded by the Agent Engine debug
    system. Exit condition: removed once agent-mode trigger debugging lands.
    """
    raise NotImplementedError(_NOT_IMPLEMENTED_MESSAGE)


__all__ = ["handle_webhook", "handle_webhook_debug"]
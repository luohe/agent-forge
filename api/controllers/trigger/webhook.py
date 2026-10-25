"""Agent-mode inbound webhook trigger routes.

Two routes reverse a ``webhook_id`` to the owning app, extract the inbound
payload, dispatch a Celery task to run the Agent Session asynchronously, and
return 202 immediately. The Agent run and its audit write happen in the worker.

The routes are thin adapters: resolving, extraction, and dispatch live in
``WebhookService``. The debug route only relaxes the ``AppTrigger`` enabled
check so a not-yet-published trigger can be exercised during configuration.
"""

import logging

from flask import jsonify
from werkzeug.exceptions import RequestEntityTooLarge

from controllers.trigger import bp
from services.errors.app import QuotaExceededError
from services.trigger.webhook_service import WebhookService

logger = logging.getLogger(__name__)


@bp.route("/webhook/<string:webhook_id>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def handle_webhook(webhook_id: str):
    """Published inbound webhook route.

    Ensures the trigger is enabled and not rate-limited, extracts the request
    payload, dispatches an async run, and returns 202 without waiting.
    """
    try:
        webhook_trigger, app = WebhookService.get_webhook_trigger(webhook_id)
    except QuotaExceededError as e:
        return jsonify({"status": "failed", "error": str(e)}), 429
    except ValueError as e:
        return jsonify({"status": "failed", "error": str(e)}), 404

    try:
        webhook_data = WebhookService.extract_webhook_data(webhook_trigger)
        WebhookService.trigger_workflow_execution(webhook_trigger, webhook_data, app=app)
    except RequestEntityTooLarge:
        raise
    except ValueError as e:
        return jsonify({"status": "failed", "error": str(e)}), 400

    return jsonify({"status": "accepted"}), 202


@bp.route("/webhook-debug/<string:webhook_id>", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def handle_webhook_debug(webhook_id: str):
    """Debug inbound webhook route.

    Same ingestion as ``handle_webhook``, but resolves the trigger in debug mode
    (no ``AppTrigger`` enabled/rate-limit check) to support configuration testing.
    """
    try:
        webhook_trigger, app = WebhookService.get_webhook_trigger(webhook_id, is_debug=True)
    except ValueError as e:
        return jsonify({"status": "failed", "error": str(e)}), 404

    try:
        webhook_data = WebhookService.extract_webhook_data(webhook_trigger)
        WebhookService.trigger_workflow_execution(webhook_trigger, webhook_data, app=app)
    except RequestEntityTooLarge:
        raise
    except ValueError as e:
        return jsonify({"status": "failed", "error": str(e)}), 400

    return jsonify({"status": "accepted"}), 202


__all__ = ["handle_webhook", "handle_webhook_debug"]

"""Trigger endpoint URL generation.

The public trigger blueprints live under ``/triggers`` (see
``controllers.trigger.__init__``): webhook at ``/triggers/webhook/<id>`` and
``/triggers/webhook-debug/<id>``, plugin at ``/triggers/plugin/<id>``. These
helpers assemble the absolute endpoint from the configured trigger base URL.

``base_url`` is derived from ``dify_config.TRIGGER_URL`` and is module-level so
callers/tests can observe and override it without coupling to the config
singleton.
"""

from yarl import URL

from configs import dify_config

base_url: URL = URL(dify_config.TRIGGER_URL)


def generate_plugin_trigger_endpoint_url(endpoint_id: str) -> str:
    """Absolute URL for a plugin trigger endpoint."""
    return str(base_url / "triggers" / "plugin" / endpoint_id)


def generate_webhook_trigger_endpoint(webhook_id: str, debug: bool = False) -> str:
    """Absolute URL for a webhook trigger, debug variant when ``debug`` is True."""
    segment = "webhook-debug" if debug else "webhook"
    return str(base_url / "triggers" / segment / webhook_id)

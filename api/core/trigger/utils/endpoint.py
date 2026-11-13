"""Trigger endpoint URL generation.

The public trigger blueprints live under ``/triggers`` (see
``controllers.trigger.__init__``): webhook at ``/triggers/webhook/<id>`` and
``/triggers/webhook-debug/<id>``, plugin at ``/triggers/plugin/<id>``. These
helpers assemble the absolute endpoint from the appropriate public base URL.

Webhook endpoints are served by the same API server as the service API, so their
URLs resolve from ``SERVICE_API_URL`` (falling back to ``CONSOLE_API_URL`` and the
incoming request host) — the same domain as the rest of the platform — rather
than a separate ``TRIGGER_URL``. That separate value defaulted to ``localhost``
and leaked into the URL shown to users in production.

Plugin endpoints keep the ``TRIGGER_URL``-derived ``base_url`` because they are
also assembled inside Celery tasks where no request context exists. ``base_url``
is module-level so callers/tests can observe and override it without coupling to
the config singleton.
"""

from yarl import URL

from configs import dify_config

# Plugin trigger endpoints are assembled in background tasks (no request context),
# so they keep a config-derived base. Webhooks are resolved per-request below.
base_url: URL = URL(dify_config.TRIGGER_URL)


def _webhook_base_url() -> URL:
    """Resolve the public base URL for webhook endpoints.

    Webhooks share the service API's public domain: prefer ``SERVICE_API_URL``,
    then ``CONSOLE_API_URL``, then the incoming request host. The request-host
    fallback mirrors the ``SERVICE_API_URL or request.host_url`` pattern used
    elsewhere for the service-API base.
    """
    from flask import request

    configured = dify_config.SERVICE_API_URL or dify_config.CONSOLE_API_URL
    if configured:
        return URL(configured)
    return URL(request.host_url.rstrip("/"))


def generate_plugin_trigger_endpoint_url(endpoint_id: str) -> str:
    """Absolute URL for a plugin trigger endpoint."""
    return str(base_url / "triggers" / "plugin" / endpoint_id)


def generate_webhook_trigger_endpoint(webhook_id: str, debug: bool = False) -> str:
    """Absolute URL for a webhook trigger, debug variant when ``debug`` is True."""
    segment = "webhook-debug" if debug else "webhook"
    return str(_webhook_base_url() / "triggers" / segment / webhook_id)

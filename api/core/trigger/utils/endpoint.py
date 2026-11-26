"""Trigger endpoint URL generation.

The public trigger blueprints live under ``/triggers`` (see
``controllers.trigger.__init__``): webhook at ``/triggers/webhook/<id>`` and
``/triggers/webhook-debug/<id>``, plugin at ``/triggers/plugin/<id>``. These
helpers assemble the absolute endpoint from the appropriate public base URL.

``TRIGGER_URL`` defaults to ``http://localhost:5001``. That default used to be
baked into plugin callback URLs even when ``SERVICE_API_URL`` / ``CONSOLE_API_URL``
or the incoming request host already named the public origin. A loopback
``TRIGGER_URL`` is therefore ignored when a public origin is available. An
explicit non-loopback ``TRIGGER_URL`` still wins, so a dedicated callback domain
can differ from the console origin. Celery refresh has no request, and then
falls back to the configured public origin.
"""

from yarl import URL

from configs import dify_config

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_public_base(value: str) -> bool:
    if not value:
        return False
    parsed = URL(value)
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.host or "").lower().strip("[]")
    return bool(host) and host not in _LOOPBACK_HOSTS


def _first_public_base(*candidates: str) -> URL | None:
    for candidate in candidates:
        if _is_public_base(candidate):
            return URL(candidate)
    return None


def _request_base_url() -> URL | None:
    from flask import has_request_context, request

    if not has_request_context():
        return None
    return URL(request.host_url.rstrip("/"))


def _plugin_base_url() -> URL:
    """Public origin for plugin trigger callbacks.

    Prefer an explicit non-loopback ``TRIGGER_URL``, then the same public
    origins webhooks use. Loopback defaults must not beat those.
    """
    configured = _first_public_base(
        dify_config.TRIGGER_URL,
        dify_config.SERVICE_API_URL,
        dify_config.CONSOLE_API_URL,
    )
    if configured is not None:
        return configured

    request_base = _request_base_url()
    if request_base is not None:
        return request_base

    for candidate in (dify_config.SERVICE_API_URL, dify_config.CONSOLE_API_URL, dify_config.TRIGGER_URL):
        if candidate:
            return URL(candidate)
    return URL("http://localhost:5001")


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
    return str(_plugin_base_url() / "triggers" / "plugin" / endpoint_id)


def generate_webhook_trigger_endpoint(webhook_id: str, debug: bool = False) -> str:
    """Absolute URL for a webhook trigger, debug variant when ``debug`` is True."""
    segment = "webhook-debug" if debug else "webhook"
    return str(_webhook_base_url() / "triggers" / segment / webhook_id)

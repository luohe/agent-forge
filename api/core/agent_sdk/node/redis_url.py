"""Redis connection URL builder for the Node Agent runtime.

The Node Agent connects to Redis for volatile runtime state (heartbeat, per-App
runtime index). It builds the connection URL from ``dify_config`` fields here so
the node entrypoint does not hand-roll URL assembly or leak credentials.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus, urlunparse


def build_redis_url(config: Any) -> str:
    scheme = "rediss" if getattr(config, "REDIS_USE_SSL", False) else "redis"
    username = getattr(config, "REDIS_USERNAME", None) or None
    password = getattr(config, "REDIS_PASSWORD", None) or None

    userinfo = ""
    if username:
        userinfo = quote_plus(str(username))
    if password:
        password_part = quote_plus(str(password))
        userinfo = f"{userinfo}:{password_part}" if userinfo else f":{password_part}"
    if userinfo:
        userinfo = f"{userinfo}@"

    host = config.REDIS_HOST
    port = config.REDIS_PORT
    db = getattr(config, "REDIS_DB", 0)
    return urlunparse((scheme, f"{userinfo}{host}:{port}", f"/{db}", "", "", ""))

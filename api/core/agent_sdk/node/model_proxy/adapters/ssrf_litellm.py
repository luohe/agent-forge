"""LiteLLM HTTP handler constrained by Dify's outbound SSRF proxy policy."""

from __future__ import annotations

import ssl
from collections.abc import Callable, Mapping
from typing import Any, override

import httpx
from aiohttp import ClientSession
from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler, get_default_headers, get_ssl_configuration
from litellm.types.llms.custom_http import VerifyTypes

from configs import dify_config
from core.helper.ssrf_proxy import is_ssrf_proxy_configured


class SSRFLiteLLMAsyncHTTPHandler(AsyncHTTPHandler):
    """Keep every LiteLLM client, including retry clients, on Dify's proxy route.

    The proxy URLs are platform-level ② config (agent-node-logical-binding infra
    TRD §5): when a ``platform_config_provider`` is injected they are re-read on
    every client creation (the request path), so a config-pull refresh reroutes
    without a process restart; the env values stay as the pre-binding fallback.
    """

    def __init__(
        self,
        *,
        ssl_verify: VerifyTypes | None = None,
        platform_config_provider: Callable[[], Mapping[str, Any] | None] | None = None,
    ) -> None:
        self._ssl_verify = ssl_verify
        self._platform_config_provider = platform_config_provider
        super().__init__(
            timeout=httpx.Timeout(
                timeout=dify_config.SSRF_DEFAULT_TIME_OUT,
                connect=dify_config.SSRF_DEFAULT_CONNECT_TIME_OUT,
                read=dify_config.SSRF_DEFAULT_READ_TIME_OUT,
                write=dify_config.SSRF_DEFAULT_WRITE_TIME_OUT,
            ),
            ssl_verify=ssl_verify,
        )

    def _proxy_urls(self) -> tuple[str | None, str | None, str | None]:
        config = self._platform_config_provider() if self._platform_config_provider is not None else None
        if config:
            return (
                config.get("ssrf_proxy_all_url") or None,
                config.get("ssrf_proxy_http_url") or None,
                config.get("ssrf_proxy_https_url") or None,
            )
        return (
            dify_config.SSRF_PROXY_ALL_URL or None,
            dify_config.SSRF_PROXY_HTTP_URL or None,
            dify_config.SSRF_PROXY_HTTPS_URL or None,
        )

    @property
    def proxy_configured(self) -> bool:
        if self._platform_config_provider is not None:
            all_url, http_url, https_url = self._proxy_urls()
            return bool(all_url) or (bool(http_url) and bool(https_url))
        return is_ssrf_proxy_configured()

    @override
    def create_client(
        self,
        timeout: float | httpx.Timeout | None,
        event_hooks: Mapping[str, list[Callable[..., Any]]] | None,
        ssl_verify: VerifyTypes | None = None,
        shared_session: ClientSession | None = None,
    ) -> httpx.AsyncClient:
        del shared_session  # Dify requires an httpx transport with explicit proxy routing.
        verify = get_ssl_configuration(self._ssl_verify if ssl_verify is None else ssl_verify)
        limits = httpx.Limits(
            max_connections=dify_config.SSRF_POOL_MAX_CONNECTIONS,
            max_keepalive_connections=dify_config.SSRF_POOL_MAX_KEEPALIVE_CONNECTIONS,
            keepalive_expiry=dify_config.SSRF_POOL_KEEPALIVE_EXPIRY,
        )
        common: dict[str, Any] = {
            "timeout": timeout,
            "event_hooks": event_hooks,
            "verify": verify,
            "headers": get_default_headers(),
            "limits": limits,
            "trust_env": False,
            "follow_redirects": False,
        }
        all_url, http_url, https_url = self._proxy_urls()
        if all_url:
            common["proxy"] = all_url
        elif http_url and https_url:
            transport_verify: bool | str | ssl.SSLContext = verify
            common["mounts"] = {
                "http://": httpx.AsyncHTTPTransport(
                    proxy=http_url,
                    verify=transport_verify,
                    limits=limits,
                ),
                "https://": httpx.AsyncHTTPTransport(
                    proxy=https_url,
                    verify=transport_verify,
                    limits=limits,
                ),
            }
        return httpx.AsyncClient(**common)


def create_ssrf_litellm_handler(
    *, platform_config_provider: Callable[[], Mapping[str, Any] | None] | None = None
) -> SSRFLiteLLMAsyncHTTPHandler:
    """Create the process-shared LiteLLM handler at the model-proxy composition root."""
    return SSRFLiteLLMAsyncHTTPHandler(platform_config_provider=platform_config_provider)

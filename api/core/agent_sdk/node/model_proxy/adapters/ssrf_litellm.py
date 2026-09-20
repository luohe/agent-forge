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
    """Keep every LiteLLM client, including retry clients, on Dify's proxy route."""

    def __init__(self, *, ssl_verify: VerifyTypes | None = None) -> None:
        self._ssl_verify = ssl_verify
        super().__init__(
            timeout=httpx.Timeout(
                timeout=dify_config.SSRF_DEFAULT_TIME_OUT,
                connect=dify_config.SSRF_DEFAULT_CONNECT_TIME_OUT,
                read=dify_config.SSRF_DEFAULT_READ_TIME_OUT,
                write=dify_config.SSRF_DEFAULT_WRITE_TIME_OUT,
            ),
            ssl_verify=ssl_verify,
        )

    @property
    def proxy_configured(self) -> bool:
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
        if dify_config.SSRF_PROXY_ALL_URL:
            common["proxy"] = dify_config.SSRF_PROXY_ALL_URL
        elif dify_config.SSRF_PROXY_HTTP_URL and dify_config.SSRF_PROXY_HTTPS_URL:
            transport_verify: bool | str | ssl.SSLContext = verify
            common["mounts"] = {
                "http://": httpx.AsyncHTTPTransport(
                    proxy=dify_config.SSRF_PROXY_HTTP_URL,
                    verify=transport_verify,
                    limits=limits,
                ),
                "https://": httpx.AsyncHTTPTransport(
                    proxy=dify_config.SSRF_PROXY_HTTPS_URL,
                    verify=transport_verify,
                    limits=limits,
                ),
            }
        return httpx.AsyncClient(**common)


def create_ssrf_litellm_handler() -> SSRFLiteLLMAsyncHTTPHandler:
    """Create the process-shared LiteLLM handler at the model-proxy composition root."""
    return SSRFLiteLLMAsyncHTTPHandler()

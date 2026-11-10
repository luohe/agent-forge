"""SSRF-bound sync httpx client for the console-side LiteLLM runtime (agent-model-config).

与 Node 侧 `core/agent_sdk/node/model_proxy/adapters/ssrf_litellm.py` 同一出口策略的
同步版本：所有模型出站流量一律走 SSRF 代理（squid 放开，统一过墙）。当配置了自建
`api_base` 而代理未配置时，上层必须 fail-closed（`requires_proxy` 守卫）。
"""

from __future__ import annotations

import threading

import httpx

from configs import dify_config
from core.helper.ssrf_proxy import is_ssrf_proxy_configured
from graphon.model_runtime.errors.invoke import InvokeBadRequestError

_lock = threading.Lock()
_shared_client: httpx.Client | None = None


def _build_client() -> httpx.Client:
    timeout = httpx.Timeout(
        timeout=dify_config.SSRF_DEFAULT_TIME_OUT,
        connect=dify_config.SSRF_DEFAULT_CONNECT_TIME_OUT,
        read=dify_config.SSRF_DEFAULT_READ_TIME_OUT,
        write=dify_config.SSRF_DEFAULT_WRITE_TIME_OUT,
    )
    limits = httpx.Limits(
        max_connections=dify_config.SSRF_POOL_MAX_CONNECTIONS,
        max_keepalive_connections=dify_config.SSRF_POOL_MAX_KEEPALIVE_CONNECTIONS,
        keepalive_expiry=dify_config.SSRF_POOL_KEEPALIVE_EXPIRY,
    )
    common: dict = {
        "timeout": timeout,
        "limits": limits,
        "trust_env": False,
        "follow_redirects": False,
    }
    if dify_config.SSRF_PROXY_ALL_URL:
        common["proxy"] = dify_config.SSRF_PROXY_ALL_URL
    elif dify_config.SSRF_PROXY_HTTP_URL and dify_config.SSRF_PROXY_HTTPS_URL:
        common["mounts"] = {
            "http://": httpx.HTTPTransport(proxy=dify_config.SSRF_PROXY_HTTP_URL, limits=limits),
            "https://": httpx.HTTPTransport(proxy=dify_config.SSRF_PROXY_HTTPS_URL, limits=limits),
        }
    return httpx.Client(**common)


def shared_ssrf_sync_client() -> httpx.Client | None:
    """进程级共享的 SSRF 出站客户端；代理未配置时返回 None（由调用方 fail-closed）。"""
    global _shared_client
    if not is_ssrf_proxy_configured():
        return None
    if _shared_client is None:
        with _lock:
            if _shared_client is None:
                _shared_client = _build_client()
    return _shared_client


def require_proxy_for_custom_endpoint(api_base: str | None) -> None:
    """自建端点必须走 SSRF 代理——与 Node 侧 `UnsafeEndpointError` 同 fail-closed 语义。"""
    if api_base and not is_ssrf_proxy_configured():
        raise InvokeBadRequestError(description="custom model endpoint requires the Dify SSRF proxy")


def reset_shared_client_for_tests() -> None:
    """测试专用：清理共享客户端，避免代理配置在 case 间串扰。"""
    global _shared_client
    with _lock:
        if _shared_client is not None:
            _shared_client.close()
        _shared_client = None

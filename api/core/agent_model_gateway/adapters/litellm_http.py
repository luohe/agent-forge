"""Streaming HTTP adapter from the gateway to LiteLLM's Anthropic surface."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import AbstractAsyncContextManager

import aiohttp

_HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "host",
    }
)
_ALLOWED_REQUEST_HEADERS = frozenset({"content-type", "accept", "user-agent"})
_ALLOWED_TRACE_HEADERS = frozenset(
    {"x-claude-code-session-id", "x-claude-code-agent-id", "x-claude-code-parent-agent-id", "x-request-id"}
)
_ALLOWED_RESPONSE_HEADERS = frozenset({"content-type", "cache-control"})


def sanitize_request_headers(headers: Mapping[str, str], *, inference_token: str) -> dict[str, str]:
    """Allow protocol metadata while replacing every client credential and request id."""
    connection_tokens = {value.strip().lower() for value in headers.get("Connection", "").split(",") if value.strip()}
    blocked = _HOP_BY_HOP | connection_tokens | {"authorization", "x-api-key", "request-id"}
    sanitized: dict[str, str] = {"Authorization": f"Bearer {inference_token}"}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in blocked:
            continue
        allowed = (
            lowered.startswith("anthropic-") or lowered in _ALLOWED_REQUEST_HEADERS or lowered in _ALLOWED_TRACE_HEADERS
        )
        if allowed:
            canonical = {
                "content-type": "Content-Type",
                "accept": "Accept",
                "user-agent": "User-Agent",
            }.get(lowered, lowered)
            sanitized[canonical] = value
    return sanitized


def sanitize_response_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Return protocol metadata, excluding every upstream request-id value."""
    return {name: value for name, value in headers.items() if name.lower() in _ALLOWED_RESPONSE_HEADERS}


class LiteLLMResponse:
    """Owned upstream response whose entered context and connection close together."""

    def __init__(
        self,
        *,
        context: AbstractAsyncContextManager[aiohttp.ClientResponse],
        response: aiohttp.ClientResponse,
    ) -> None:
        self._context = context
        self._response = response
        self.status = response.status
        self.headers = sanitize_response_headers(response.headers)

    async def iter_chunks(self) -> AsyncIterator[bytes]:
        async for chunk in self._response.content.iter_any():
            yield chunk

    async def close(self) -> None:
        await self._context.__aexit__(None, None, None)


class LiteLLMHttpAdapter:
    """Forward rewritten message JSON to one preconfigured LiteLLM alias."""

    def __init__(
        self,
        *,
        inference_url: str,
        inference_token: str,
        connect_timeout_seconds: float,
        stream_timeout_seconds: float,
    ) -> None:
        self._inference_url = inference_url
        self._inference_token = inference_token
        self._timeout = aiohttp.ClientTimeout(
            total=None,
            connect=connect_timeout_seconds,
            sock_connect=connect_timeout_seconds,
            sock_read=stream_timeout_seconds,
        )
        self._session: aiohttp.ClientSession | None = None

    async def post_messages(self, *, body: bytes, headers: dict[str, str]) -> LiteLLMResponse:
        session = self._session
        if session is None or session.closed:
            session = aiohttp.ClientSession(timeout=self._timeout)
            self._session = session
        forwarded = sanitize_request_headers(headers, inference_token=self._inference_token)
        context = session.post(self._inference_url, data=body, headers=forwarded, allow_redirects=False)
        # aiohttp's request context manager owns cleanup only after __aenter__ succeeds.
        # On connection failure it already cleans its coroutine and the original
        # ClientError/timeout must propagate unchanged.
        response = await context.__aenter__()
        return LiteLLMResponse(context=context, response=response)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()

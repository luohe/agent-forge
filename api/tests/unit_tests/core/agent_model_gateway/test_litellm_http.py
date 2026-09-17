from __future__ import annotations

import asyncio

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from multidict import CIMultiDict

from core.agent_model_gateway.adapters.litellm_http import LiteLLMHttpAdapter, sanitize_request_headers


def test_sanitize_request_headers_preserves_protocol_but_replaces_credentials_and_request_id() -> None:
    headers = CIMultiDict(
        {
            "Authorization": "Bearer client-secret",
            "x-api-key": "client-api-key",
            "anthropic-version": "2023-06-01",
            "anthropic-beta": "prompt-caching-2024-07-31",
            "content-type": "application/json",
            "accept": "text/event-stream",
            "x-claude-code-session-id": "session-1",
            "x-request-id": "gateway-request-id",
            "request-id": "other-request-id",
            "connection": "keep-alive, x-remove-me",
            "x-remove-me": "secret",
            "host": "gateway.internal",
            "x-unrelated": "drop-me",
        }
    )

    sanitized = sanitize_request_headers(headers, inference_token="litellm-secret")

    assert sanitized == {
        "Authorization": "Bearer litellm-secret",
        "anthropic-version": "2023-06-01",
        "anthropic-beta": "prompt-caching-2024-07-31",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "x-claude-code-session-id": "session-1",
        "x-request-id": "gateway-request-id",
    }
    assert "client-secret" not in repr(sanitized)
    assert "client-api-key" not in repr(sanitized)


def test_real_aiohttp_context_lifecycle_closes_entered_response() -> None:
    async def run() -> None:
        received = asyncio.Event()

        async def messages(request: web.Request) -> web.Response:
            assert await request.read() == b'{"model":"litellm-alias"}'
            received.set()
            return web.Response(body=b"ok", headers={"X-Request-ID": "upstream-id"})

        app = web.Application()
        app.router.add_post("/v1/messages", messages)
        server = TestServer(app)
        await server.start_server()
        adapter = LiteLLMHttpAdapter(
            inference_url=str(server.make_url("/v1/messages")),
            inference_token="token",
            connect_timeout_seconds=1,
            stream_timeout_seconds=1,
        )
        try:
            response = await adapter.post_messages(body=b'{"model":"litellm-alias"}', headers={})
            assert response.headers.get("X-Request-ID") is None
            assert b"".join([chunk async for chunk in response.iter_chunks()]) == b"ok"
            await response.close()
            assert received.is_set()
        finally:
            await adapter.close()
            await server.close()

    asyncio.run(run())


def test_connection_failure_preserves_original_aiohttp_exception() -> None:
    async def run() -> None:
        adapter = LiteLLMHttpAdapter(
            inference_url="http://127.0.0.1:1/v1/messages",
            inference_token="token",
            connect_timeout_seconds=0.1,
            stream_timeout_seconds=1,
        )
        try:
            with pytest.raises(aiohttp.ClientConnectorError) as captured:
                await adapter.post_messages(body=b"{}", headers={})
            assert captured.value.os_error is not None
        finally:
            await adapter.close()

    asyncio.run(run())

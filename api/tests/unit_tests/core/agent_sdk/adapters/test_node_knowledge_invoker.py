from __future__ import annotations

import asyncio
import functools
import json

from aiohttp import web
from aiohttp.test_utils import TestServer

from core.agent_sdk.adapters.node_knowledge_invoker import NodeKnowledgeInvoker


def async_test(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


def _route() -> str:
    return "/nodes/apps/app-1/roles/preview/internal/tool-call"


def _invoker(server: TestServer, **kwargs) -> NodeKnowledgeInvoker:
    return NodeKnowledgeInvoker(
        node_url=str(server.make_url("/")).rstrip("/"),
        app_id="app-1",
        runtime_role="preview",
        instance_id="inst-1",
        generation=1,
        token="tok",
        **kwargs,
    )


async def _search(invoker: NodeKnowledgeInvoker) -> dict:
    return await invoker.search({"sets": []}, {"set_name": "set", "query": "query"}, "session-1")


@async_test
async def test_small_knowledge_result_is_returned_unchanged() -> None:
    expected = {"content": [{"type": "text", "text": "retrieved"}], "is_error": False}

    async def handler(request: web.Request) -> web.Response:
        return web.json_response(expected)

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _search(_invoker(server))

    assert result == expected


@async_test
async def test_knowledge_content_length_cap_does_not_retry_after_headers() -> None:
    calls = 0

    async def handler(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response({"content": [{"type": "text", "text": "x" * 2048}]})

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _search(_invoker(server, attempts=3, max_response_bytes=128))

    assert calls == 1
    assert result["is_error"] is True
    assert "transport limit" in result["content"][0]["text"]
    assert len(json.dumps(result).encode()) < 2048


@async_test
async def test_chunked_knowledge_response_is_bounded_without_retry() -> None:
    calls = 0

    async def handler(request: web.Request) -> web.StreamResponse:
        nonlocal calls
        calls += 1
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        await response.prepare(request)
        await response.write(b'{"content":[{"type":"text","text":"')
        await response.write(b"x" * 2048)
        await response.write(b'"}]}')
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _search(_invoker(server, attempts=3, max_response_bytes=128))

    assert calls == 1
    assert result["is_error"] is True
    assert "transport limit" in result["content"][0]["text"]
    assert len(json.dumps(result).encode()) < 2048

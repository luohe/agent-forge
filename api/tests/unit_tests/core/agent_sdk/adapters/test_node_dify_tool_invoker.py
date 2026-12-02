"""Tests for the container→Node Dify tool invoker transport.

Locks the wire contract and the two response protocols:

- the response content-type picks the read path: ``application/x-ndjson`` streams
  progress frames and returns the terminal ``result`` frame as the SDK contract;
  ``application/json`` returns the body unchanged;
- the timeout is streaming-safe (no total cap, per-read idle) for every call;
- retries happen only before the response headers arrive (connection failure /
  5xx); a body read after headers is never retried.
"""

from __future__ import annotations

import asyncio
import functools

from aiohttp import web
from aiohttp.test_utils import TestServer

from core.agent_sdk.adapters.node_dify_tool_invoker import NodeDifyToolInvoker, _read_ndjson_result


def async_test(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


def _descriptor() -> dict:
    return {
        "provider_type": "plugin",
        "provider_id": "plugin-id",
        "tool_name": "clone",
        "credential_ref_id": None,
    }


def _invoker(server: TestServer, **kwargs) -> NodeDifyToolInvoker:
    return NodeDifyToolInvoker(
        node_url=str(server.make_url("/")).rstrip("/"),
        app_id="app-1",
        runtime_role="preview",
        instance_id="inst-1",
        generation=1,
        token="tok",
        **kwargs,
    )


def _route() -> str:
    return "/nodes/apps/app-1/roles/preview/internal/tool-call"


async def _ndjson_response(request: web.Request) -> web.StreamResponse:
    response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await response.prepare(request)
    await response.write(b'{"type":"progress","bytes_written":0,"bytes_total":11}\n')
    await response.write(b'{"type":"progress","bytes_written":11,"bytes_total":11}\n')
    await response.write(
        b'{"type":"result","content":[{"type":"text","text":"repo\\nfiles=1\\nbytes=11"}],"is_error":false}\n'
    )
    await response.write_eof()
    return response


@async_test
async def test_ndjson_result_frame_is_returned_as_content_contract() -> None:
    app = web.Application()
    app.router.add_post(_route(), _ndjson_response)
    async with TestServer(app) as server:
        result = await _invoker(server)(_descriptor(), {}, tool_use_id="toolu_1")

    assert result == {"content": [{"type": "text", "text": "repo\nfiles=1\nbytes=11"}], "is_error": False}


@async_test
async def test_progress_frames_are_forwarded_to_callback() -> None:
    app = web.Application()
    app.router.add_post(_route(), _ndjson_response)
    async with TestServer(app) as server:
        progress: list[tuple[str, int, int | None]] = []
        result = await _invoker(server)(
            _descriptor(),
            {},
            tool_use_id="toolu_1",
            on_progress=lambda tid, written, total: progress.append((tid, written, total)),
        )

    assert result["is_error"] is False
    assert progress == [("toolu_1", 0, 11), ("toolu_1", 11, 11)]


@async_test
async def test_ndjson_terminal_frame_above_512_kib_supports_arbitrary_chunks() -> None:
    import json

    text = "x" * 600_000
    terminal = (
        json.dumps({"type": "result", "content": [{"type": "text", "text": text}], "is_error": False}).encode() + b"\n"
    )
    assert len(terminal) > 512 * 1024

    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await response.prepare(request)
        await response.write(b'{"type":"progress","bytes_written":1,"bytes_total":null}\n')
        chunk_size = 17 * 1024 + 3
        for start in range(0, len(terminal), chunk_size):
            await response.write(terminal[start : start + chunk_size])
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server)(_descriptor(), {})

    assert result == {"content": [{"type": "text", "text": text}], "is_error": False}


@async_test
async def test_ndjson_incremental_reader_enforces_total_cap() -> None:
    import json

    terminal = json.dumps({"type": "result", "content": [{"type": "text", "text": "x" * 600_000}]}).encode() + b"\n"

    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await response.prepare(request)
        for start in range(0, len(terminal), 8191):
            await response.write(terminal[start : start + 8191])
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server, max_response_bytes=1024)(_descriptor(), {})

    assert result["is_error"] is True
    assert "transport limit" in result["content"][0]["text"]
    assert "524288" not in result["content"][0]["text"]


@async_test
async def test_ndjson_error_result_is_preserved() -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await response.prepare(request)
        await response.write(
            b'{"type":"result","content":[{"type":"text","text":"\xe5\xaf\xbc\xe5\x85\xa5\xe6\x9c\xaa\xe5\xae\x8c\xe6\x88\x90"}],"is_error":true}\n'
        )
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server)(_descriptor(), {})

    assert result["is_error"] is True
    assert result["content"][0]["text"] == "导入未完成"


@async_test
async def test_ordinary_tool_returns_json_unchanged() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.json_response({"content": [{"type": "text", "text": "ok"}], "is_error": False})

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server)(_descriptor(), {})

    assert result == {"content": [{"type": "text", "text": "ok"}], "is_error": False}


@async_test
async def test_json_response_content_length_is_bounded_before_reading() -> None:
    calls = 0

    async def handler(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response({"content": [{"type": "text", "text": "x" * 2048}]})

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server, attempts=3, max_response_bytes=128)(_descriptor(), {})

    assert calls == 1  # a rejected response body must not be retried
    assert result["is_error"] is True
    assert "transport limit" in result["content"][0]["text"]
    assert "pagination" in result["content"][0]["text"]


@async_test
async def test_chunked_json_response_is_bounded_while_reading() -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "application/json"})
        await response.prepare(request)
        await response.write(b'{"content":[')
        await response.write(b'{"type":"text","text":"' + b"x" * 1024 + b'"}]}')
        await response.write_eof()
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server, max_response_bytes=128)(_descriptor(), {})

    assert result["is_error"] is True
    assert "transport limit" in result["content"][0]["text"]


@async_test
async def test_retries_on_5xx() -> None:
    calls = 0

    async def handler(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.json_response({"code": "boom"}, status=500)

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server, attempts=3)(_descriptor(), {})

    assert calls == 3
    assert result["is_error"] is True


@async_test
async def test_does_not_retry_after_headers() -> None:
    calls = 0

    async def handler(request: web.Request) -> web.StreamResponse:
        nonlocal calls
        calls += 1
        response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
        await response.prepare(request)
        await response.write(b'{"type":"progress","bytes_written":0,"bytes_total":null}\n')
        await response.write_eof()  # stream ends without a result frame
        return response

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server, attempts=3)(_descriptor(), {})

    assert calls == 1  # no retry after headers, even though the body read "failed"
    assert result["is_error"] is True
    assert "ended without a result" in result["content"][0]["text"]


@async_test
async def test_body_read_error_returns_clean_error() -> None:
    async def handler(request: web.Request) -> web.Response:
        return web.Response(status=200, content_type="application/json", body=b"not json")

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        result = await _invoker(server)(_descriptor(), {})

    assert result["is_error"] is True
    assert "tool execution failed" in result["content"][0]["text"]


@async_test
async def test_tool_use_id_is_forwarded_in_payload() -> None:
    seen: dict = {}

    async def handler(request: web.Request) -> web.Response:
        seen["body"] = await request.json()
        return web.json_response({"content": [{"type": "text", "text": "ok"}], "is_error": False})

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        await _invoker(server)(_descriptor(), {}, tool_use_id="toolu-42")

    assert seen["body"]["tool_use_id"] == "toolu-42"


@async_test
async def test_actor_session_and_conversation_key_are_forwarded_separately() -> None:
    seen: dict = {}

    async def handler(request: web.Request) -> web.Response:
        seen["body"] = await request.json()
        return web.json_response({"content": [{"type": "text", "text": "ok"}], "is_error": False})

    app = web.Application()
    app.router.add_post(_route(), handler)
    async with TestServer(app) as server:
        await _invoker(server)(
            _descriptor(), {}, "platform-session", conversation_key="browser-key-a", tool_use_id="toolu-42"
        )

    assert seen["body"]["session_id"] == "platform-session"
    assert seen["body"]["conversation_key"] == "browser-key-a"


def test_read_ndjson_result_parses_terminal_frame() -> None:
    # Lock the frame shape the node emits (http_surface._workspace_download_response):
    # the terminal frame carries ``content`` / ``is_error`` at the top level, next
    # to ``type``, not nested under a ``result`` key.
    import json

    class _Frame:
        def __init__(self, frames: list[str]) -> None:
            self._frames = iter(frames)

        def iter_chunked(self, _size: int):
            return self

        def __aiter__(self):
            return self

        async def __anext__(self) -> bytes:
            try:
                return next(self._frames).encode() + b"\n"
            except StopIteration:
                raise StopAsyncIteration

    class _Response:
        content = _Frame(
            [
                json.dumps({"type": "progress", "bytes_written": 0, "bytes_total": 11}),
                json.dumps({"type": "result", "content": [{"type": "text", "text": "done"}], "is_error": False}),
            ]
        )

    result = asyncio.run(_read_ndjson_result(_Response()))
    assert result == {"content": [{"type": "text", "text": "done"}], "is_error": False}

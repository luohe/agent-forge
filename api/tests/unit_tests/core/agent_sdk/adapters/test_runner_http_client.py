"""Unit tests for RunnerHttpClient (Task 14) — the Node→Runner aiohttp client.

A real aiohttp ``TestServer`` stands in for a container Runner. The key case: the
Runner writes a couple of SSE frames and then the connection drops mid-body (the
container was destroyed on a config-save rebuild / drain). aiohttp raises a
``ClientConnectionError`` (e.g. ``ServerDisconnectedError``) on the next read; the
client must treat that as a normal end-of-stream and NOT let it bubble up as an
unhandled error in the Node handler.
"""

from __future__ import annotations

import asyncio

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from core.agent_sdk.adapters.runner_http_client import RunnerHttpClient, RunnerHttpError

TOKEN = "test-runner-token"


async def _cut_after_frames(request: web.Request) -> web.StreamResponse:
    """Write two SSE frames, then drop the connection without finishing the body."""
    response = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
    # No Content-Length / chunked with an abrupt transport close => the client sees
    # the body end before it "completes" => ClientConnectionError on the next read.
    await response.prepare(request)
    await response.write(b'data: {"event":"message","answer":"partial","sequence":0}\n\n')
    await response.write(b'data: {"event":"error","code":"agent_stopped","sequence":1}\n\n')
    # Force the underlying transport shut mid-stream (container teardown).
    transport = request.transport
    if transport is not None:
        transport.close()
    return response


def _server_url(server: TestServer, path: str) -> tuple[str, str]:
    base = f"http://127.0.0.1:{server.port}"
    return base, path


def test_open_sse_get_preserves_connection_error_and_closes_session(monkeypatch) -> None:
    closed: list[bool] = []
    original_close = aiohttp.ClientSession.close

    async def tracked_close(session) -> None:
        closed.append(True)
        await original_close(session)

    monkeypatch.setattr(aiohttp.ClientSession, "close", tracked_close)

    async def run() -> None:
        client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
        with pytest.raises(aiohttp.ClientConnectorError):
            await client.open_sse_get("http://127.0.0.1:1", "/sessions/s1/events")

    asyncio.run(run())
    assert closed == [True]


def test_stream_sse_get_ends_cleanly_on_connection_drop() -> None:
    async def run() -> None:
        app = web.Application()
        app.router.add_get("/sessions/s1/events", _cut_after_frames)
        server = TestServer(app)
        await server.start_server()
        try:
            client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
            base, path = _server_url(server, "/sessions/s1/events")
            # Must not raise: the mid-stream connection drop is a clean EOF.
            chunks = [c async for c in client.stream_sse_get(base, path)]
            body = b"".join(chunks)
            assert b'"answer":"partial"' in body
            assert b'"code":"agent_stopped"' in body
        finally:
            await server.close()

    asyncio.run(run())


def test_stream_sse_ends_cleanly_on_connection_drop() -> None:
    async def run() -> None:
        app = web.Application()
        app.router.add_post("/sessions/s1/messages", _cut_after_frames)
        server = TestServer(app)
        await server.start_server()
        try:
            client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
            base, path = _server_url(server, "/sessions/s1/messages")
            chunks = [c async for c in client.stream_sse(base, path, {"text": "hi"})]
            assert b'"answer":"partial"' in b"".join(chunks)
        finally:
            await server.close()

    asyncio.run(run())


def test_open_sse_post_eagerly_checks_status_preserves_run_id_and_first_frame() -> None:
    async def run() -> None:
        opened: list[bool] = []

        async def handler(request: web.Request) -> web.StreamResponse:
            assert await request.json() == {"text": "hi"}
            opened.append(True)
            response = web.StreamResponse(
                status=200,
                headers={"Content-Type": "text/event-stream", "X-Run-ID": "run-1"},
            )
            await response.prepare(request)
            await response.write(b'data: {"event":"message_accepted","run_id":"run-1"}\n\n')
            await response.write_eof()
            return response

        app = web.Application()
        app.router.add_post("/sessions/s1/runs", handler)
        server = TestServer(app)
        await server.start_server()
        try:
            client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
            base, path = _server_url(server, "/sessions/s1/runs")
            stream = await client.open_sse_post(base, path, {"text": "hi"})
            assert opened == [True]
            assert stream.run_id == "run-1"
            chunks = [chunk async for chunk in stream]
            assert b"message_accepted" in b"".join(chunks)
        finally:
            await server.close()

    asyncio.run(run())


def test_open_sse_post_raises_before_returning_stream() -> None:
    async def run() -> None:
        async def handler(_request: web.Request) -> web.Response:
            return web.json_response({"code": "session_busy"}, status=409)

        app = web.Application()
        app.router.add_post("/sessions/s1/runs", handler)
        server = TestServer(app)
        await server.start_server()
        try:
            client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
            base, path = _server_url(server, "/sessions/s1/runs")
            with pytest.raises(aiohttp.ClientResponseError) as excinfo:
                await client.open_sse_post(base, path, {"text": "hi"})
            assert excinfo.value.status == 409
        finally:
            await server.close()

    asyncio.run(run())


def test_request_json_preserves_runner_error_code() -> None:
    async def run() -> None:
        async def handler(_request: web.Request) -> web.Response:
            return web.json_response({"code": "runtime_control_rejected", "message": "closing"}, status=409)

        app = web.Application()
        app.router.add_post("/sessions/s1/stop", handler)
        server = TestServer(app)
        await server.start_server()
        try:
            client = RunnerHttpClient(runner_token=TOKEN, stream_read_timeout_seconds=1200)
            base, path = _server_url(server, "/sessions/s1/stop")
            with pytest.raises(RunnerHttpError) as excinfo:
                await client.request_json("POST", base, path, {"run_id": "run-1"})
            assert excinfo.value.status == 409
            assert excinfo.value.response_code == "runtime_control_rejected"
        finally:
            await server.close()

    asyncio.run(run())

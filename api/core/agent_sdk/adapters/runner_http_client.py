"""RunnerHttpClient (Task 14) — the Node→Runner asyncio HTTP client.

``RunnerProxy`` owns App→endpoint topology and hands this client a resolved base
URL (``http://127.0.0.1:{port}``); the client only speaks HTTP + Bearer against it,
knowing nothing about apps or containers. The Node Agent runs on aiohttp, so this
is asyncio (not the gevent Console→Node transport).

The Bearer token is the node-wide ``AGENT_RUNNER_TOKEN`` injected into every App
container at create time, so one token authenticates the whole node's Runners.

Timeouts (Release It!): a message SSE turn can idle between deltas while the model
thinks, so the streaming socket-read window is generous while connect stays short;
plain JSON calls (stop/list/get) use a short bounded total timeout.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import aiohttp

# A run can idle between SSE deltas; bound the connect and per-read waits rather
# than the whole stream, so a healthy long turn is not cut off but a dead socket is.
_STREAM_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=10.0, sock_read=300.0)
_JSON_TIMEOUT = aiohttp.ClientTimeout(total=30.0)


class RunnerHttpClient:
    """Thin aiohttp client to a container Runner, authenticated by a Bearer token."""

    def __init__(self, *, runner_token: str) -> None:
        self._headers = {"Authorization": f"Bearer {runner_token}"}

    async def stream_sse(self, base_url: str, path: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        """POST to the Runner and yield the SSE body chunk-by-chunk, unmodified."""
        async with aiohttp.ClientSession(headers=self._headers, timeout=_STREAM_TIMEOUT) as session:
            async with session.post(f"{base_url}{path}", json=body) as response:
                response.raise_for_status()
                async for chunk in response.content.iter_any():
                    yield chunk

    async def request_json(
        self, method: str, base_url: str, path: str, body: dict[str, Any] | None = None
    ) -> Any:
        """Issue a bounded JSON request (stop/list/get) and return the parsed body."""
        async with aiohttp.ClientSession(headers=self._headers, timeout=_JSON_TIMEOUT) as session:
            async with session.request(method, f"{base_url}{path}", json=body) as response:
                response.raise_for_status()
                return await response.json()

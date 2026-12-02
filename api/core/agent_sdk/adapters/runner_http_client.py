"""RunnerHttpClient (Task 14) — the Node→Runner asyncio HTTP client.

``RunnerProxy`` owns App→endpoint topology and hands this client a resolved base
URL (``http://127.0.0.1:{port}``); the client only speaks HTTP + Bearer against it,
knowing nothing about apps or containers. The Node Agent runs on aiohttp, so this
is asyncio (not the gevent Console→Node transport).

The Bearer token is generated per runtime instance and generation, injected only
into that App container, and selected by ``RunnerProxy`` for the target runtime.

Timeouts (Release It!): a message SSE turn can idle between deltas while the model
thinks, so the streaming socket-read window is generous while connect stays short;
plain JSON calls (stop/list/get) use a short bounded total timeout.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any, override

import aiohttp

from core.agent_sdk.node.runner_proxy import RunnerEventStream

logger = logging.getLogger(__name__)

# A run can idle between SSE deltas; bound the connect and per-read waits rather
# than the whole stream. The read window is injected from APP_MAX_EXECUTION_TIME
# plus the shared shutdown buffer at the composition root.
_STREAM_CONNECT_TIMEOUT_SECONDS = 10.0
_JSON_TIMEOUT = aiohttp.ClientTimeout(total=30.0)
# The pre-teardown drain (POST /drain) waits server-side up to its own budget
# (5s) for in-flight runs to reach their terminal; give the client a slightly
# larger total so the server's bounded result wins the race rather than the
# client timing out first. Passed explicitly by RunnerProxy.drain.
_DRAIN_TIMEOUT = aiohttp.ClientTimeout(total=6.0)


class RunnerHttpError(aiohttp.ClientResponseError):
    """Runner HTTP error preserving its machine-readable JSON response code."""

    def __init__(self, cause: aiohttp.ClientResponseError, *, code: str | None) -> None:
        super().__init__(
            cause.request_info,
            cause.history,
            status=cause.status,
            message=cause.message,
            headers=cause.headers,
        )
        # ClientResponseError.code is aiohttp's deprecated alias for status;
        # use a distinct field so the numeric HTTP status is never overwritten.
        self.response_code = code


class RunnerHttpStream(RunnerEventStream):
    """Already-open Runner response whose status was checked before iteration."""

    def __init__(self, *, session: aiohttp.ClientSession, context: Any, response: aiohttp.ClientResponse) -> None:
        self._session = session
        self._context = context
        self._response = response
        self._closed = False

    @property
    @override
    def run_id(self) -> str | None:
        return self._response.headers.get("X-Run-ID")

    @override
    def __aiter__(self) -> AsyncIterator[bytes]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[bytes]:
        try:
            async for chunk in self._response.content.iter_any():
                yield chunk
        except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError):
            logger.debug("Runner closed the events stream mid-body; ending cleanly")
        finally:
            await self.close()

    @override
    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._context.__aexit__(None, None, None)
        await self._session.close()


class RunnerHttpClient:
    """Thin aiohttp client to one Runner credential selected by the caller."""

    def __init__(self, *, runner_token: str, stream_read_timeout_seconds: float | None = None) -> None:
        if stream_read_timeout_seconds is None:
            from configs import dify_config
            from core.agent_sdk.adapters.node_http_transport import stream_read_timeout_seconds as derive_timeout

            stream_read_timeout_seconds = derive_timeout(dify_config.APP_MAX_EXECUTION_TIME)
        self._headers = {"Authorization": f"Bearer {runner_token}"}
        self._stream_timeout = aiohttp.ClientTimeout(
            total=None,
            sock_connect=_STREAM_CONNECT_TIMEOUT_SECONDS,
            sock_read=stream_read_timeout_seconds,
        )

    async def open_sse_post(self, base_url: str, path: str, body: dict[str, Any]) -> RunnerEventStream:
        """Open and validate a finite POST SSE response before returning it."""
        session = aiohttp.ClientSession(headers=self._headers, timeout=self._stream_timeout)
        context = session.post(f"{base_url}{path}", json=body)
        entered = False
        try:
            response = await context.__aenter__()
            entered = True
            response.raise_for_status()
        except BaseException:
            if entered:
                await context.__aexit__(None, None, None)
            await session.close()
            raise
        return RunnerHttpStream(session=session, context=context, response=response)

    async def stream_sse(self, base_url: str, path: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        """POST to the Runner and yield the SSE body chunk-by-chunk, unmodified.

        A connection drop mid-body (``ClientConnectionError`` — the container was
        destroyed on a config-save rebuild / drain, or the Runner went away) is a
        normal end-of-stream for an SSE relay, not a fault: yield what arrived and
        stop, so it does not bubble up as an unhandled error in the Node handler.
        """
        async with aiohttp.ClientSession(headers=self._headers, timeout=self._stream_timeout) as session:
            async with session.post(f"{base_url}{path}", json=body) as response:
                response.raise_for_status()
                try:
                    async for chunk in response.content.iter_any():
                        yield chunk
                except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError):
                    logger.debug("Runner closed the SSE stream mid-body (POST %s); ending cleanly", path)

    async def open_sse_get(self, base_url: str, path: str) -> RunnerEventStream:
        """Open and validate the Runner events stream before returning its handle."""
        session = aiohttp.ClientSession(headers=self._headers, timeout=self._stream_timeout)
        context = session.get(f"{base_url}{path}")
        entered = False
        try:
            response = await context.__aenter__()
            entered = True
            response.raise_for_status()
        except BaseException:
            if entered:
                await context.__aexit__(None, None, None)
            await session.close()
            raise
        return RunnerHttpStream(session=session, context=context, response=response)

    async def stream_sse_get(self, base_url: str, path: str) -> AsyncIterator[bytes]:
        """GET the Runner's session-level events SSE and yield it chunk-by-chunk.

        Same generous streaming timeout as the POST variant: the events channel
        is long-lived and can idle between deltas. A ``ClientConnectionError`` is
        expected and benign here — the long-lived events stream is cut when the
        container is torn down (config-save rebuild) — so it ends the relay
        cleanly rather than surfacing as an unhandled error in the Node handler
        (mirrors the Console→Node hop's RemoteProtocolError handling).
        """
        async with aiohttp.ClientSession(headers=self._headers, timeout=self._stream_timeout) as session:
            async with session.get(f"{base_url}{path}") as response:
                response.raise_for_status()
                try:
                    async for chunk in response.content.iter_any():
                        yield chunk
                except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError):
                    logger.debug("Runner closed the events stream mid-body (GET %s); ending cleanly", path)

    async def request_bytes(self, base_url: str, path: str) -> tuple[bytes, dict[str, str]]:
        """Issue a bounded GET and preserve the Runner's validated content headers."""
        async with aiohttp.ClientSession(headers=self._headers, timeout=_JSON_TIMEOUT) as session:
            async with session.get(f"{base_url}{path}") as response:
                response.raise_for_status()
                return await response.read(), dict(response.headers)

    async def request_json(
        self,
        method: str,
        base_url: str,
        path: str,
        body: dict[str, Any] | None = None,
        timeout: aiohttp.ClientTimeout | None = None,
    ) -> Any:
        """Issue a bounded JSON request (stop/list/get/drain) and return the parsed body.

        ``timeout`` overrides the default short JSON budget — the drain call passes
        :data:`_DRAIN_TIMEOUT` so it can wait out the server-side graceful stop.
        """
        async with aiohttp.ClientSession(headers=self._headers, timeout=timeout or _JSON_TIMEOUT) as session:
            async with session.request(method, f"{base_url}{path}", json=body) as response:
                try:
                    response.raise_for_status()
                except aiohttp.ClientResponseError as cause:
                    try:
                        payload = await response.json()
                    except (aiohttp.ClientError, ValueError):
                        payload = None
                    code = payload.get("code") if isinstance(payload, dict) else None
                    raise RunnerHttpError(cause, code=code if isinstance(code, str) else None) from cause
                return await response.json()

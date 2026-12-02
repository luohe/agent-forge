"""Container-to-Node Dify tool execution transport.

The container's ``@tool`` handlers never execute a Dify tool in place (决策 0):
credentials live in the backend, and the container has no DB or ``tenant_id``.
Instead each handler forwards the descriptor + call args to the Node's internal
tool-execution endpoint over the same Bearer control-plane channel the
``NodeCompletionReporter`` already uses.

Key boundary: the container does **not** send ``tenant_id``. It sends only
``app_id`` (already in the container's env); the Node re-derives the owning
tenant from the trusted ``apps`` row (``api-tenant-boundary`` — never trust a
caller-supplied tenant id).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import aiohttp

from core.agent_sdk.adapters.bounded_json_response import (
    DEFAULT_MAX_RESPONSE_BYTES,
    ResponseTooLargeError,
    read_bounded_json,
    response_size_error,
)

logger = logging.getLogger(__name__)

_TOOL_CALL_PATH = "nodes/apps/{app_id}/roles/{runtime_role}/internal/tool-call"
_READ_CHUNK_BYTES = 64 * 1024


class NodeDifyToolInvoker:
    """Forward a Dify tool call to the Node and return the SDK content contract."""

    def __init__(
        self,
        *,
        node_url: str,
        app_id: str,
        runtime_role: str,
        instance_id: str,
        generation: int,
        token: str,
        attempts: int = 3,
        timeout_seconds: float = 60.0,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
    ) -> None:
        self._url = f"{node_url.rstrip('/')}/{_TOOL_CALL_PATH.format(app_id=app_id, runtime_role=runtime_role)}"
        self._token = token
        self._instance_id = instance_id
        self._generation = generation
        self._attempts = attempts
        self._timeout_seconds = timeout_seconds
        if max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        self._max_response_bytes = max_response_bytes

    async def __call__(
        self,
        descriptor: dict[str, Any],
        args: dict[str, Any],
        session_id: str | None = None,
        *,
        conversation_key: str | None = None,
        tool_use_id: str | None = None,
        on_progress: Callable[[str, int, int | None], None] | None = None,
    ) -> dict[str, Any]:
        """Invoke one tool; returns the SDK ``{"content":[...]}`` (or ``is_error``) payload.

        ``session_id`` is optional and only carried so the Node can attribute a
        login-state tool call to the real requesting actor (same mechanism as the
        knowledge invoker). ``conversation_key`` is a separate, caller-owned
        identity forwarded to Dify as ``conversation_id`` for stateful tools.
        The container never sends ``tenant_id``.
        """
        payload: dict[str, Any] = {
            "provider_type": descriptor.get("provider_type"),
            "provider_id": descriptor.get("provider_id"),
            "tool_name": descriptor.get("tool_name"),
            "credential_ref_id": descriptor.get("credential_ref_id"),
            "tool_parameters": args,
            # Identity for Node-side runner-token verification (A1/B2): no tenant_id.
            "instance_id": self._instance_id,
            "generation": self._generation,
        }
        if session_id is not None:
            payload["session_id"] = session_id
        if conversation_key is not None:
            payload["conversation_key"] = conversation_key
        if tool_use_id is not None:
            payload["tool_use_id"] = tool_use_id
        headers = {"Authorization": f"Bearer {self._token}"}
        # Streaming-safe timeout for every call: no total cap, per-read idle. The
        # response content-type (NDJSON vs JSON) picks the read path, so there's no
        # per-tool marker. Retries happen only before the response headers arrive
        # (connection failure / 5xx); a body read after headers is never retried.
        timeout = aiohttp.ClientTimeout(
            total=None,
            sock_connect=self._timeout_seconds,
            sock_read=self._timeout_seconds,
        )
        last_status: int | None = None
        for attempt in range(self._attempts):
            session = aiohttp.ClientSession(timeout=timeout)
            try:
                response = await session.post(self._url, json=payload, headers=headers)
            except (TimeoutError, aiohttp.ClientError):
                await session.close()
                if attempt + 1 < self._attempts:
                    await asyncio.sleep(0.1 * (2**attempt))
                continue
            except Exception as exc:
                await session.close()
                logger.warning("tool-call failed (%s): %s", last_status, exc)
                return _error_result(f"tool execution transport failure: {exc}")
            except BaseException:
                # CancelledError (session stop / interrupt): close the connection
                # so the node sees the disconnect, then let cancellation propagate.
                await session.close()
                raise

            last_status = response.status
            if response.status >= 500:
                response.close()
                await session.close()
                if attempt + 1 < self._attempts:
                    await asyncio.sleep(0.1 * (2**attempt))
                continue

            # 2xx/4xx: headers arrived, read the body once without retrying.
            try:
                return await self._read_response(response, tool_use_id=tool_use_id, on_progress=on_progress)
            except Exception as exc:
                # Body read failed (read idle timeout / mid-stream drop / bad JSON):
                # no retry past headers, but surface a clean error instead of raising.
                logger.warning("tool-call body read failed (%s): %s", last_status, exc)
                return _error_result(f"tool execution failed: {exc}")
            finally:
                await session.close()
        return _error_result(f"tool execution unreachable after {self._attempts} attempts (HTTP {last_status})")

    async def _read_response(
        self,
        response: aiohttp.ClientResponse,
        *,
        tool_use_id: str | None = None,
        on_progress: Callable[[str, int, int | None], None] | None = None,
    ) -> dict[str, Any]:
        """Read one 2xx/4xx response body. Never retried past this point."""
        if response.content_length is not None and response.content_length > self._max_response_bytes:
            raise ResponseTooLargeError(response_size_error(self._max_response_bytes))
        if response.content_type == "application/x-ndjson":
            return await _read_ndjson_result(
                response,
                tool_use_id=tool_use_id,
                on_progress=on_progress,
                max_response_bytes=self._max_response_bytes,
            )
        detail = await read_bounded_json(response, self._max_response_bytes)
        if response.status < 300:
            return detail
        return _error_result(f"tool execution rejected (HTTP {response.status}): {detail}")


async def _read_ndjson_result(
    response: aiohttp.ClientResponse,
    *,
    tool_use_id: str | None = None,
    on_progress: Callable[[str, int, int | None], None] | None = None,
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
) -> dict[str, Any]:
    """Consume progress frames and return the single terminal tool result."""
    try:
        async for raw_line in _iter_bounded_ndjson_lines(response, max_response_bytes):
            line = raw_line.decode("utf-8").strip()
            if not line:
                continue
            try:
                frame = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return _error_result(f"invalid tool response stream: {exc}")
            if not isinstance(frame, dict):
                return _error_result("invalid tool response stream: frame must be an object")
            frame_type = frame.get("type")
            if frame_type == "progress":
                if on_progress is not None and tool_use_id is not None:
                    on_progress(tool_use_id, frame.get("bytes_written"), frame.get("bytes_total"))
                continue
            if frame_type == "result":
                content = frame.get("content")
                if isinstance(content, list):
                    return {"content": content, "is_error": bool(frame.get("is_error", False))}
                return _error_result("invalid tool response stream: malformed result")
            return _error_result(f"invalid tool response stream: unknown frame type {frame_type!r}")
    except ResponseTooLargeError as error:
        return _error_result(str(error))
    return _error_result("tool response stream ended without a result")


async def _iter_bounded_ndjson_lines(response: aiohttp.ClientResponse, max_bytes: int) -> AsyncIterator[bytes]:
    """Split NDJSON without aiohttp's 512 KiB per-line readuntil limit."""
    received_bytes = 0
    line = bytearray()
    async for chunk in response.content.iter_chunked(_READ_CHUNK_BYTES):
        received_bytes += len(chunk)
        if received_bytes > max_bytes:
            raise ResponseTooLargeError(response_size_error(max_bytes))
        start = 0
        while True:
            newline = chunk.find(b"\n", start)
            if newline < 0:
                line.extend(chunk[start:])
                break
            line.extend(chunk[start : newline + 1])
            yield bytes(line)
            line.clear()
            start = newline + 1
    if line:
        yield bytes(line)


def _error_result(message: str) -> dict[str, Any]:
    """An ``is_error`` result mirrors how the SDK reports an errant tool outcome."""
    return {"content": [{"type": "text", "text": message}], "is_error": True}

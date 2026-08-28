"""RunnerProxy — forwards Node Agent traffic to the in-container Runner (Task 8, §4/§5).

The Node Agent proxies session traffic between the Console API and the container's
Runner (:8080) without interpreting it: SSE chunks are forwarded verbatim (Dify's
``data: {json}\\n\\n`` frames plus ``: ping`` comments) and file uploads are relayed
as multipart. Message bodies are never parsed here — the Node Agent is a transport
hop (contract §4: "SSE 与第 3.4 节事件同构，Node Agent 原样转发").

The Runner HTTP client is injected so this stays testable and framework-neutral;
no ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol


class _RunnerClient(Protocol):
    def stream_sse(self, path: str, body: dict[str, Any]) -> AsyncIterator[bytes]: ...
    async def upload(self, path: str, filename: str, content: bytes) -> dict[str, Any]: ...


class RunnerProxy:
    """Byte-for-byte relay of Runner SSE and upload traffic."""

    def __init__(self, *, client: _RunnerClient) -> None:
        self._client = client

    async def stream_sse(self, app_id: str, session_id: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        """Forward the Runner's message SSE stream chunk-by-chunk, unmodified."""
        path = f"/sessions/{session_id}/messages"
        async for chunk in self._client.stream_sse(path, body):
            yield chunk

    async def proxy_upload(self, app_id: str, filename: str, content: bytes) -> dict[str, Any]:
        """Relay one file upload to the Runner and return its result envelope."""
        return await self._client.upload(f"/apps/{app_id}/files", filename, content)

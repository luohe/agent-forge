"""RunnerProxy — forwards Node Agent traffic to the in-container Runner (Task 8/14, §4/§5).

The Node Agent proxies session traffic between the Console API and a container's
Runner (:8080) without interpreting it: SSE chunks are forwarded verbatim (Dify's
``data: {json}\\n\\n`` frames plus ``: ping`` comments). Message bodies are never
parsed here — the Node Agent is a transport hop (contract §4).

One Node hosts many App containers, each on its own random loopback port, so the
proxy owns the topology: it resolves ``app_id → 127.0.0.1:{port}`` through the
injected ``ContainerManager`` (ensuring the container exists first), then hands the
resolved base URL to the injected HTTP ``client``. The client stays thin — it only
speaks HTTP + Bearer against a base URL it is given, with no knowledge of apps or
containers.

Backend-neutral: no ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol

from core.agent_sdk.application.contracts import RuntimeStatus


class _RunnerClient(Protocol):
    def stream_sse(self, base_url: str, path: str, body: dict[str, Any]) -> AsyncIterator[bytes]: ...
    async def request_json(self, method: str, base_url: str, path: str, body: dict[str, Any] | None = None) -> Any: ...


class _ContainerLocator(Protocol):
    """Resolves an App's container so its Runner endpoint can be reached."""

    async def ensure(self, app_id: str, node_id: str, data_path: str) -> Any: ...
    async def self_check(self, app_id: str) -> RuntimeStatus | None: ...


class RunnerNotReachableError(RuntimeError):
    """The App's container has no reachable Runner endpoint yet."""


class RunnerProxy:
    """Resolves each App's Runner endpoint and relays traffic to it."""

    def __init__(
        self,
        *,
        client: _RunnerClient,
        locator: _ContainerLocator,
        node_id: str,
        apps_root: str,
    ) -> None:
        self._client = client
        self._locator = locator
        self._node_id = node_id
        self._apps_root = apps_root.rstrip("/")

    async def _base_url(self, app_id: str) -> str:
        """Resolve ``app_id`` to its Runner base URL (``http://127.0.0.1:{port}``).

        The container is ensured first (cold-start rebuild, idempotent and
        concurrency-safe in ``ContainerManager``), then inspected for its loopback
        endpoint. A still-missing endpoint is a not-reachable fault, surfaced for
        the control plane to translate.
        """
        await self._locator.ensure(app_id, self._node_id, f"{self._apps_root}/{app_id}")
        status = await self._locator.self_check(app_id)
        if status is None or not status.endpoint:
            raise RunnerNotReachableError(app_id)
        return f"http://{status.endpoint}"

    async def stream_sse(self, app_id: str, session_id: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        """Forward the Runner's message SSE stream chunk-by-chunk, unmodified."""
        base_url = await self._base_url(app_id)
        path = f"/sessions/{session_id}/messages"
        async for chunk in self._client.stream_sse(base_url, path, body):
            yield chunk

    async def stop(self, app_id: str, session_id: str) -> dict[str, Any]:
        """Ask the Runner to stop the session's active run (contract §5)."""
        base_url = await self._base_url(app_id)
        return await self._client.request_json("POST", base_url, f"/sessions/{session_id}/stop")

    async def list_sessions(self, app_id: str) -> Any:
        # Listing is a read-only enumeration issued as soon as Preview opens,
        # which is exactly when ``_base_url`` may have just cold-started the
        # container: the endpoint can be resolved a beat before the Runner
        # accepts connections, so the first call races and the socket is refused
        # or dropped mid-handshake. That race means "no sessions yet", not a
        # fault — fold the transport-level connection error into the proxy's own
        # not-reachable signal so the caller answers an empty list (the detail
        # probe drives the initializing wait). A real HTTP status from a live
        # Runner (ClientResponseError) is NOT caught here and still surfaces.
        import aiohttp

        base_url = await self._base_url(app_id)
        try:
            return await self._client.request_json("GET", base_url, "/sessions")
        except aiohttp.ClientConnectionError as exc:
            raise RunnerNotReachableError(app_id) from exc

    async def get_messages(self, app_id: str, session_id: str) -> Any:
        # Same cold-start race as list_sessions: a session is selected the instant
        # Preview opens, so the endpoint can resolve a beat before the Runner
        # accepts connections and this history read is refused / dropped
        # mid-handshake. That means "no readable history yet", not a fault — fold
        # the transport-level connection error into the not-reachable signal so
        # the caller answers an empty history (the detail probe re-hydrates once
        # the container is ready). A real HTTP status (ClientResponseError) from a
        # live Runner is NOT caught here and still surfaces.
        import aiohttp

        base_url = await self._base_url(app_id)
        try:
            return await self._client.request_json("GET", base_url, f"/sessions/{session_id}/messages")
        except aiohttp.ClientConnectionError as exc:
            raise RunnerNotReachableError(app_id) from exc

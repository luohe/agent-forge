"""RunnerProxy — forwards Node Agent traffic to the in-container Runner (Task 8/14, §4/§5).

The Node Agent proxies session traffic between the Console API and a container's
Runner (:8080) without interpreting it: SSE chunks are forwarded verbatim (Dify's
``data: {json}\\n\\n`` frames plus ``: ping`` comments). Message bodies are never
parsed here — the Node Agent is a transport hop (contract §4).

One Node hosts many App containers. A host-mode Node uses each container's random
loopback port, while a containerized Node uses the Runner's Docker-network
``container_ip:8080`` endpoint. The proxy owns neither topology: it receives the
resolved endpoint from the injected ``ContainerManager`` and hands the base URL to
the injected HTTP ``client``. The client stays thin — it only
speaks HTTP + Bearer against a base URL it is given, with no knowledge of apps or
containers.

Backend-neutral: no ``claude_agent_sdk`` / ``docker`` import.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol
from uuid import uuid4

from core.agent_sdk.application.contracts import RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


class RunnerEventStream(Protocol):
    @property
    def run_id(self) -> str | None: ...

    def __aiter__(self) -> AsyncIterator[bytes]: ...
    async def close(self) -> None: ...


class _RunnerClient(Protocol):
    def stream_sse(self, base_url: str, path: str, body: dict[str, Any]) -> AsyncIterator[bytes]: ...
    async def open_sse_post(self, base_url: str, path: str, body: dict[str, Any]) -> RunnerEventStream: ...
    async def open_sse_get(self, base_url: str, path: str) -> RunnerEventStream: ...
    def stream_sse_get(self, base_url: str, path: str) -> AsyncIterator[bytes]: ...
    async def request_bytes(self, base_url: str, path: str) -> tuple[bytes, dict[str, str]]: ...
    async def request_json(
        self,
        method: str,
        base_url: str,
        path: str,
        body: dict[str, Any] | None = None,
        timeout: Any = None,
    ) -> Any: ...


class _ContainerLocator(Protocol):
    """Resolves an App's container endpoint and physical generation."""

    async def self_check(self, key: RuntimeInstanceKey) -> RuntimeStatus | None: ...
    def runtime_identity(self, key: RuntimeInstanceKey) -> tuple[str, int] | None: ...


class RunnerNotReachableError(RuntimeError):
    """The App's container has no reachable Runner endpoint yet."""


class RunnerStartingError(RuntimeError):
    """The container is running with a resolved endpoint, but the Runner has not
    accepted a connection yet (still importing / binding :8080 after start).

    Distinct from :class:`RunnerNotReachableError` — that is the terminal "the
    container is physically gone" signal (``self_check`` found no endpoint), while
    this is the transient "started but not ready" state the Node is itself driving.
    Callers must surface it as "starting", never as "gone".
    """


class RunnerProxy:
    """Resolves each App's Runner endpoint and relays traffic to it."""

    def __init__(
        self,
        *,
        client: _RunnerClient | None,
        locator: _ContainerLocator,
        node_id: str,
        apps_root: str,
        client_for_runtime: Callable[[RuntimeInstanceKey, str, int], _RunnerClient] | None = None,
    ) -> None:
        self._client = client
        self._client_for_runtime = client_for_runtime
        self._locator = locator
        self._node_id = node_id
        self._apps_root = apps_root.rstrip("/")

    def _runtime_client(self, key: RuntimeInstanceKey) -> _RunnerClient:
        if self._client_for_runtime is None:
            if self._client is None:
                raise RunnerNotReachableError(key.app_id)
            return self._client
        identity = self._locator.runtime_identity(key)
        if identity is None:
            raise RunnerNotReachableError(key.app_id)
        return self._client_for_runtime(key, *identity)

    async def _base_url(self, key: RuntimeInstanceKey) -> str:
        """Resolve ``app_id`` to its host-loopback or Docker-network Runner URL.

        Resolves the endpoint via ``self_check`` ONLY — the proxy never creates a
        container. Container creation happens exclusively on the credentialed
        control-plane path (``POST /ensure`` with the resolved per-agent
        ``runtime_env``); a lazy credential-less create here would race a
        config-save rebuild and cold-start a container with NO Anthropic
        credentials (the "Not logged in" bug). A missing endpoint is a
        not-reachable fault the control plane translates (it drives the
        credentialed (re)build and the initializing wait).
        """
        status = await self._locator.self_check(key)
        if status is None or not status.endpoint:
            raise RunnerNotReachableError(key.app_id)
        return f"http://{status.endpoint}"

    async def stream_sse(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> AsyncIterator[bytes]:
        """Forward the Runner's message SSE stream chunk-by-chunk, unmodified."""
        base_url = await self._base_url(key)
        path = f"/sessions/{session_id}/messages"
        async for chunk in self._runtime_client(key).stream_sse(base_url, path, body):
            yield chunk

    async def open_run(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> RunnerEventStream:
        """Open the finite Runner Run stream before the Node commits HTTP 200."""
        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).open_sse_post(base_url, f"/sessions/{session_id}/runs", body)
        except Exception as exc:
            import aiohttp

            if isinstance(exc, aiohttp.ClientConnectionError):
                raise RunnerStartingError(key.app_id) from exc
            raise

    async def open_events(self, key: RuntimeInstanceKey, session_id: str) -> RunnerEventStream:
        """Resolve and open the Runner events stream before the Node commits HTTP 200."""
        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).open_sse_get(base_url, f"/sessions/{session_id}/events")
        except Exception as exc:
            import aiohttp

            if isinstance(exc, aiohttp.ClientConnectionError):
                raise RunnerStartingError(key.app_id) from exc
            raise

    async def open_app_events(self, key: RuntimeInstanceKey) -> RunnerEventStream:
        """Open the Runner's app-scoped invalidation stream (阶段 C, contract §4.2)."""
        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).open_sse_get(base_url, "/app-events")
        except Exception as exc:
            import aiohttp

            if isinstance(exc, aiohttp.ClientConnectionError):
                raise RunnerStartingError(key.app_id) from exc
            raise

    async def stream_events(self, key: RuntimeInstanceKey, session_id: str) -> AsyncIterator[bytes]:
        """Forward the Runner's session-level events SSE (GET) chunk-by-chunk."""
        stream = await self.open_events(key, session_id)
        try:
            async for chunk in stream:
                yield chunk
        finally:
            await stream.close()

    async def inject_message(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any:
        """POST a message to the Runner for injection; returns the JSON ack."""
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json("POST", base_url, f"/sessions/{session_id}/messages", body)
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def get_attachment_content(
        self, key: RuntimeInstanceKey, session_id: str, message_uuid: str, block_index: int, *, download: bool
    ) -> tuple[bytes, dict[str, str]]:
        import aiohttp

        base_url = await self._base_url(key)
        query = "?download=true" if download else ""
        path = f"/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content{query}"
        try:
            return await self._runtime_client(key).request_bytes(base_url, path)
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def stop(
        self, key: RuntimeInstanceKey, session_id: str, *, run_id: str | None = None, client_message_id: str
    ) -> dict[str, Any]:
        """Ask the Runner to stop the optionally identified active run.

        The node mints its own command id. The caller's id stays on the control
        request and is not forwarded to the runner.
        """
        import aiohttp

        del client_message_id
        base_url = await self._base_url(key)
        body = {"client_message_id": f"node-stop-{uuid4().hex}", "run_id": run_id}
        try:
            return await self._runtime_client(key).request_json("POST", base_url, f"/sessions/{session_id}/stop", body)
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> Any:
        """Forward a HITL interaction answer to the Runner (contract §4.1).

        Returns the Runner's JSON ack; a 404/409 from the Runner (unknown /
        already-resolved interaction) surfaces as the client's HTTP error so the
        control plane can translate it — it is NOT folded into not-reachable. A
        transport-level connection refusal is the "started but not ready" state
        and folds into :class:`RunnerStartingError` like every other proxy call.
        """
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, f"/sessions/{session_id}/interactions/{request_id}/resolve", decision
            )
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def set_permission_mode(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any:
        """Forward a permission-mode switch control command to the Runner (§4.2)."""
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, f"/sessions/{session_id}/runtime/permission-mode", body
            )
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def set_model(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any:
        """Forward a model switch control command to the Runner (§4.3)."""
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, f"/sessions/{session_id}/runtime/model", body
            )
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def drain(self, key: RuntimeInstanceKey, timeout: float) -> dict[str, Any]:
        """Gracefully drain the app's in-flight runs just before container teardown.

        Called from the recreate (config-save rebuild) path, immediately before
        the container is destroyed, so each active run is interrupted and awaited
        to its ``agent_stopped`` terminal — the front-end sees a neutral stop over
        its live events stream instead of a hard-cut.

        Unlike every other proxy call, this resolves the endpoint via
        ``self_check`` and NEVER ``ensure``: cold-starting a container that is
        about to be destroyed is nonsense. A not-running / unreachable container
        (no endpoint, or a connection dropped as it goes away) is a no-op, not a
        fault — there is nothing to gracefully stop. Best-effort: the caller
        destroys the container regardless.
        """
        import aiohttp

        status = await self._locator.self_check(key)
        if status is None or not status.endpoint:
            return {"drained": 0, "reason": "not_running"}
        base_url = f"http://{status.endpoint}"
        # Give the client a slightly larger budget than the server-side drain so
        # the server's bounded result wins the race rather than the client timing
        # out first (Release It!: client timeout > server work budget).
        client_timeout = aiohttp.ClientTimeout(total=timeout + 1.0)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, "/drain", {"timeout": timeout}, timeout=client_timeout
            )
        except aiohttp.ClientConnectionError:
            return {"drained": 0, "reason": "not_running"}

    async def list_sessions(self, key: RuntimeInstanceKey) -> Any:
        # Listing is a read-only enumeration issued as soon as Preview opens, when
        # the control plane may have just (re)built the container via a credentialed
        # ensure: the endpoint resolves a beat before the Runner accepts
        # connections, so the first call races and the socket is refused or dropped
        # mid-handshake. That race means "no sessions yet", not a fault — fold the
        # transport-level connection error into RunnerStartingError (started but not
        # ready), which the HTTP surface answers as an empty list. A real HTTP status
        # from a live Runner
        # (ClientResponseError) is NOT caught here and still surfaces.
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json("GET", base_url, "/sessions")
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def get_messages(self, key: RuntimeInstanceKey, session_id: str) -> Any:
        # Same first-connect race as list_sessions on the history-hydrate path: a
        # session is selected the instant Preview opens, so the endpoint can resolve
        # a beat before the Runner (just brought up by the control-plane ensure)
        # accepts connections, and this history read is refused / dropped
        # mid-handshake. That means "no readable history yet", not a fault — fold
        # the transport-level connection error into RunnerStartingError (started but
        # not ready), which the HTTP surface answers as runner_starting so the detail
        # probe re-hydrates once the container is ready. A real HTTP status
        # (ClientResponseError) from a live
        # Runner is NOT caught here and still surfaces.
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json("GET", base_url, f"/sessions/{session_id}/messages")
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def delete_session(self, key: RuntimeInstanceKey, session_id: str) -> Any:
        """Forward a single transcript delete to the Runner (§4.8).

        A 409 ``session_busy`` / 500 ``session_delete_failed`` from a live Runner
        is a real HTTP status (ClientResponseError) and is NOT caught here — the
        HTTP surface maps it back to the same code so the control plane's gateway
        can translate it to a busy/failed verdict. A transport-level connection
        refusal folds into RunnerStartingError like every other proxy call.
        """
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json("DELETE", base_url, f"/sessions/{session_id}")
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def delete_many(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any:
        """Forward a batch transcript delete to the Runner (一键清空归档, §4.9)."""
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, "/sessions/delete-many", {"session_ids": session_ids}
            )
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

    async def run_statuses(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any:
        """Forward the read-only running/idle projection request to the Runner (§3.3)."""
        import aiohttp

        base_url = await self._base_url(key)
        try:
            return await self._runtime_client(key).request_json(
                "POST", base_url, "/sessions/run-status", {"session_ids": session_ids}
            )
        except aiohttp.ClientConnectionError as exc:
            raise RunnerStartingError(key.app_id) from exc

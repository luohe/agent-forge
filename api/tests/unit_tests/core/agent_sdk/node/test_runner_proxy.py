"""Unit tests for RunnerProxy (Task 14) — App→Runner endpoint resolution.

One Node hosts many App containers, so the proxy must resolve ``app_id`` to the
host-loopback or Docker-network endpoint before relaying. These tests
drive it with a fake locator (ContainerManager-shaped) and a fake client so the
resolution, the ensure-before-reach ordering, and the not-reachable fault are
asserted without Docker or the network.
"""

from __future__ import annotations

import asyncio
from typing import Any

from core.agent_sdk.application.contracts import RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node.runner_proxy import RunnerNotReachableError, RunnerProxy, RunnerStartingError


class FakeLocator:
    def __init__(self, *, endpoint: str | None, instance_id: str = "instance-1", generation: int = 1) -> None:
        self._endpoint = endpoint
        self._identity = (instance_id, generation)
        self.ensured: list[tuple[str, str, str]] = []

    def runtime_identity(self, _key: RuntimeInstanceKey) -> tuple[str, int] | None:
        return self._identity if self._endpoint is not None else None

    async def ensure(self, app_id: str, node_id: str, data_path: str) -> Any:
        self.ensured.append((app_id, node_id, data_path))
        return object()

    async def self_check(self, key: RuntimeInstanceKey) -> RuntimeStatus | None:
        if self._endpoint is None:
            return None
        return RuntimeStatus(runtime_id=f"cid-{key.app_id}-{key.role.value}", running=True, endpoint=self._endpoint)


class _FakeEventStream:
    def __init__(self, *, run_id: str | None = None) -> None:
        self.closed = False
        self.run_id = run_id

    async def __aiter__(self):
        yield b"data: {}\n\n"

    async def close(self) -> None:
        self.closed = True


class FakeClient:
    def __init__(self) -> None:
        self.stream_args: tuple[str, str, dict[str, Any]] | None = None
        self.get_stream_args: tuple[str, str] | None = None
        self.event_stream: _FakeEventStream | None = None
        self.post_stream_args: tuple[str, str, dict[str, Any]] | None = None
        self.json_calls: list[tuple[str, str, str, dict[str, Any] | None]] = []
        self.json_timeouts: list[float | None] = []

    async def stream_sse(self, base_url: str, path: str, body: dict[str, Any]):
        self.stream_args = (base_url, path, body)
        yield b"data: {}\n\n"

    async def open_sse_post(self, base_url: str, path: str, body: dict[str, Any]):
        self.post_stream_args = (base_url, path, body)
        self.event_stream = _FakeEventStream(run_id="run-1")
        return self.event_stream

    async def open_sse_get(self, base_url: str, path: str):
        self.get_stream_args = (base_url, path)
        self.event_stream = _FakeEventStream()
        return self.event_stream

    async def stream_sse_get(self, base_url: str, path: str):
        stream = await self.open_sse_get(base_url, path)
        async for chunk in stream:
            yield chunk

    async def request_json(self, method, base_url, path, body=None, timeout=None):
        self.json_calls.append((method, base_url, path, body))
        self.json_timeouts.append(timeout)
        return {"ok": True}


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


def _proxy(endpoint: str | None):
    locator = FakeLocator(endpoint=endpoint)
    client = FakeClient()
    proxy = RunnerProxy(client=client, locator=locator, node_id="node-a", apps_root="/data/agent-apps")
    return proxy, locator, client


def test_stream_resolves_via_self_check_without_ensuring() -> None:
    async def run() -> None:
        proxy, locator, client = _proxy("127.0.0.1:49201")
        chunks = [c async for c in proxy.stream_sse(_key(), "s1", {"text": "hi"})]

        # The proxy NEVER creates a container: it only resolves the endpoint via
        # self_check. The container is created solely by the credentialed control
        # plane ensure (Entry A) — a lazy credential-less create here would race a
        # config-save rebuild and cold-start a container with no Anthropic creds.
        assert locator.ensured == []
        assert client.stream_args == (
            "http://127.0.0.1:49201",
            "/sessions/s1/messages",
            {"text": "hi"},
        )
        assert chunks == [b"data: {}\n\n"]

    asyncio.run(run())


def test_open_run_eagerly_opens_runner_post_stream() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49205")
        stream = await proxy.open_run(_key(), "s1", {"text": "hi"})
        assert stream.run_id == "run-1"
        assert client.post_stream_args == (
            "http://127.0.0.1:49205",
            "/sessions/s1/runs",
            {"text": "hi"},
        )
        assert [chunk async for chunk in stream] == [b"data: {}\n\n"]
        await stream.close()
        assert stream.closed is True

    asyncio.run(run())


def test_stream_events_targets_events_endpoint_via_get() -> None:
    async def run() -> None:
        proxy, locator, client = _proxy("127.0.0.1:49205")
        chunks = [c async for c in proxy.stream_events(_key(), "s1")]
        # Endpoint resolved via self_check only — no container creation on the proxy.
        assert locator.ensured == []
        assert client.get_stream_args == ("http://127.0.0.1:49205", "/sessions/s1/events")
        assert chunks == [b"data: {}\n\n"]
        assert client.event_stream is not None
        assert client.event_stream.closed is True

    asyncio.run(run())


def test_base_url_never_ensures_only_self_checks() -> None:
    # Core of the fix: _base_url resolves the endpoint via self_check and NEVER
    # ensures. A resolvable endpoint is returned; a missing one raises
    # RunnerNotReachable — but in neither case does the proxy create a container.
    async def run() -> None:
        proxy, locator, _ = _proxy("127.0.0.1:49250")
        base = await proxy._base_url(_key())
        assert base == "http://127.0.0.1:49250"
        assert locator.ensured == []

        proxy2, locator2, _ = _proxy(endpoint=None)
        try:
            await proxy2._base_url(_key())
        except RunnerNotReachableError:
            pass
        else:
            raise AssertionError("expected RunnerNotReachableError when no endpoint")
        assert locator2.ensured == []

    asyncio.run(run())


def test_proxy_selects_client_by_role_instance_and_generation() -> None:
    async def run() -> None:
        locator = FakeLocator(endpoint="127.0.0.1:49206", instance_id="instance-9", generation=4)
        selected: list[tuple[RuntimeInstanceKey, str, int]] = []
        client = FakeClient()

        def client_for_runtime(key: RuntimeInstanceKey, instance_id: str, generation: int) -> FakeClient:
            selected.append((key, instance_id, generation))
            return client

        proxy = RunnerProxy(
            client=None,
            locator=locator,
            node_id="node-a",
            apps_root="/data/agent-apps",
            client_for_runtime=client_for_runtime,
        )
        await proxy.inject_message(_key(RuntimeRole.PUBLISHED), "s1", {"text": "hi"})

        assert selected == [(_key(RuntimeRole.PUBLISHED), "instance-9", 4)]

    asyncio.run(run())


def test_inject_message_posts_to_messages_endpoint() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49206")
        result = await proxy.inject_message(_key(), "s1", {"text": "hi"})
        assert result == {"ok": True}
        assert client.json_calls == [("POST", "http://127.0.0.1:49206", "/sessions/s1/messages", {"text": "hi"})]

    asyncio.run(run())


def test_stop_calls_runner_stop_endpoint() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49202")
        result = await proxy.stop(_key(), "s1", run_id="run-1", client_message_id="message-1")
        assert result == {"ok": True}
        method, base_url, path, body = client.json_calls[0]
        assert (method, base_url, path) == ("POST", "http://127.0.0.1:49202", "/sessions/s1/stop")
        assert body["run_id"] == "run-1"
        assert body["client_message_id"].startswith("node-stop-")

    asyncio.run(run())


def test_drain_uses_self_check_and_never_cold_starts() -> None:
    # drain runs just before the container is destroyed on a config-save rebuild:
    # it must NOT ensure/cold-start the container (that would fight the teardown).
    # It resolves the endpoint via self_check only, and POSTs the app-scoped /drain.
    async def run() -> None:
        proxy, locator, client = _proxy("127.0.0.1:49208")
        result = await proxy.drain(_key(), timeout=5.0)
        assert result == {"ok": True}
        assert locator.ensured == []  # never ensured — no cold-start
        assert client.json_calls == [("POST", "http://127.0.0.1:49208", "/drain", {"timeout": 5.0})]

    asyncio.run(run())


def test_drain_is_noop_when_container_not_running() -> None:
    # No endpoint (container already gone / never started): drain is a no-op, not
    # a fault — there is nothing to gracefully stop before teardown.
    async def run() -> None:
        proxy, _, client = _proxy(endpoint=None)
        result = await proxy.drain(_key(), timeout=5.0)
        assert result == {"drained": 0, "reason": "not_running"}
        assert client.json_calls == []

    asyncio.run(run())


def test_drain_folds_connection_error_into_noop() -> None:
    # The container is being torn down; a connection refused/dropped mid-drain is
    # expected, not a fault. Fold it into a no-op so teardown proceeds.
    import aiohttp

    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49209")

        async def _boom(method, base_url, path, body=None, timeout=None):
            raise aiohttp.ServerDisconnectedError("container going away")

        client.request_json = _boom  # type: ignore[assignment]
        result = await proxy.drain(_key(), timeout=5.0)
        assert result == {"drained": 0, "reason": "not_running"}

    asyncio.run(run())


def test_list_and_get_route_to_runner() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49203")
        await proxy.list_sessions(_key())
        await proxy.get_messages(_key(), "s1")
        assert client.json_calls == [
            ("GET", "http://127.0.0.1:49203", "/sessions", None),
            ("GET", "http://127.0.0.1:49203", "/sessions/s1/messages", None),
        ]

    asyncio.run(run())


def test_delete_delete_many_and_run_status_route_to_runner() -> None:
    # The three session-management RPCs (single delete, batch delete, run-status
    # projection) forward to the Runner with the exact method/path/body the Runner
    # http_surface exposes (§4.8/§4.9/§3.3). These are the routes that were
    # previously missing on the Node, which made every run_status projection
    # fall back to idle and broke 一键清空归档.
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49210")
        await proxy.delete_session(_key(), "s1")
        await proxy.delete_many(_key(), ["s1", "s2"])
        await proxy.run_statuses(_key(), ["s1", "s2"])
        assert client.json_calls == [
            ("DELETE", "http://127.0.0.1:49210", "/sessions/s1", None),
            ("POST", "http://127.0.0.1:49210", "/sessions/delete-many", {"session_ids": ["s1", "s2"]}),
            ("POST", "http://127.0.0.1:49210", "/sessions/run-status", {"session_ids": ["s1", "s2"]}),
        ]

    asyncio.run(run())


def test_missing_endpoint_raises_not_reachable() -> None:
    async def run() -> None:
        proxy, _, _ = _proxy(endpoint=None)
        try:
            [c async for c in proxy.stream_sse(_key(), "s1", {})]
        except RunnerNotReachableError:
            pass
        else:
            raise AssertionError("expected RunnerNotReachableError when endpoint is unknown")

    asyncio.run(run())


def test_list_sessions_folds_cold_start_connection_error_into_starting() -> None:
    # The endpoint resolves (container just cold-started) but the Runner has not
    # begun accepting connections yet, so the first list call is refused/dropped
    # mid-handshake. That race means "started but not ready", so the proxy folds
    # the aiohttp connection error into RunnerStartingError — which the HTTP
    # surface answers as an empty list, never as container-gone. A live Runner's
    # HTTP status error (ClientResponseError) is a different type and must still
    # surface.
    import aiohttp

    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49204")

        async def _boom(method, base_url, path, body=None):
            raise aiohttp.ServerDisconnectedError("runner not up yet")

        client.request_json = _boom  # type: ignore[assignment]
        try:
            await proxy.list_sessions(_key())
        except RunnerStartingError:
            pass
        else:
            raise AssertionError("expected RunnerStartingError on cold-start connection drop")

    asyncio.run(run())


def test_list_sessions_does_not_swallow_http_status_error() -> None:
    # A live Runner returning a real HTTP error is a genuine fault, not a
    # cold-start race — it must propagate, never be masked as an empty list.
    import aiohttp

    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49205")

        async def _status_error(method, base_url, path, body=None):
            raise aiohttp.ClientResponseError(request_info=None, history=(), status=500)  # type: ignore[arg-type]

        client.request_json = _status_error  # type: ignore[assignment]
        try:
            await proxy.list_sessions(_key())
        except aiohttp.ClientResponseError:
            pass
        except RunnerNotReachableError:
            raise AssertionError("HTTP status error must not be folded into not-reachable")

    asyncio.run(run())


def test_get_messages_folds_cold_start_connection_error_into_starting() -> None:
    # Same cold-start race as list_sessions, on the history-hydrate path: a
    # session is selected the instant Preview opens, so the endpoint may resolve
    # a beat before the Runner accepts connections. That race means "no readable
    # history yet", not a fault — fold the connection error into
    # RunnerStartingError so the HTTP surface answers runner_starting (never
    # container-gone), and the detail probe re-hydrates once the Runner is ready.
    import aiohttp

    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49206")

        async def _boom(method, base_url, path, body=None):
            raise aiohttp.ServerDisconnectedError("runner not up yet")

        client.request_json = _boom  # type: ignore[assignment]
        try:
            await proxy.get_messages(_key(), "s1")
        except RunnerStartingError:
            pass
        else:
            raise AssertionError("expected RunnerStartingError on cold-start connection drop")

    asyncio.run(run())


def test_get_messages_does_not_swallow_http_status_error() -> None:
    # A live Runner's HTTP error on the history path is a genuine fault and must
    # propagate, never be masked as empty history.
    import aiohttp

    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49207")

        async def _status_error(method, base_url, path, body=None):
            raise aiohttp.ClientResponseError(request_info=None, history=(), status=500)  # type: ignore[arg-type]

        client.request_json = _status_error  # type: ignore[assignment]
        try:
            await proxy.get_messages(_key(), "s1")
        except aiohttp.ClientResponseError:
            pass
        except RunnerNotReachableError:
            raise AssertionError("HTTP status error must not be folded into not-reachable")

    asyncio.run(run())

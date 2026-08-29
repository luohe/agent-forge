"""Unit tests for RunnerProxy (Task 14) — App→Runner endpoint resolution.

One Node hosts many App containers on random loopback ports, so the proxy must
resolve ``app_id`` to the right ``127.0.0.1:{port}`` before relaying. These tests
drive it with a fake locator (ContainerManager-shaped) and a fake client so the
resolution, the ensure-before-reach ordering, and the not-reachable fault are
asserted without Docker or the network.
"""

from __future__ import annotations

import asyncio
from typing import Any

from core.agent_sdk.application.contracts import RuntimeStatus
from core.agent_sdk.node.runner_proxy import RunnerNotReachableError, RunnerProxy


class FakeLocator:
    def __init__(self, *, endpoint: str | None) -> None:
        self._endpoint = endpoint
        self.ensured: list[tuple[str, str, str]] = []

    async def ensure(self, app_id: str, node_id: str, data_path: str) -> Any:
        self.ensured.append((app_id, node_id, data_path))
        return object()

    async def self_check(self, app_id: str) -> RuntimeStatus | None:
        if self._endpoint is None:
            return None
        return RuntimeStatus(runtime_id=f"cid-{app_id}", running=True, endpoint=self._endpoint)


class FakeClient:
    def __init__(self) -> None:
        self.stream_args: tuple[str, str, dict[str, Any]] | None = None
        self.json_calls: list[tuple[str, str, str, dict[str, Any] | None]] = []

    async def stream_sse(self, base_url: str, path: str, body: dict[str, Any]):
        self.stream_args = (base_url, path, body)
        yield b"data: {}\n\n"

    async def request_json(self, method, base_url, path, body=None):
        self.json_calls.append((method, base_url, path, body))
        return {"ok": True}


def _proxy(endpoint: str | None):
    locator = FakeLocator(endpoint=endpoint)
    client = FakeClient()
    proxy = RunnerProxy(client=client, locator=locator, node_id="node-a", apps_root="/data/agent-apps")
    return proxy, locator, client


def test_stream_ensures_then_targets_resolved_endpoint() -> None:
    async def run() -> None:
        proxy, locator, client = _proxy("127.0.0.1:49201")
        chunks = [c async for c in proxy.stream_sse("app-1", "s1", {"text": "hi"})]

        # The container is ensured before it is reached (cold-start rebuild), with
        # the app's own data path derived from apps_root.
        assert locator.ensured == [("app-1", "node-a", "/data/agent-apps/app-1")]
        assert client.stream_args == (
            "http://127.0.0.1:49201",
            "/sessions/s1/messages",
            {"text": "hi"},
        )
        assert chunks == [b"data: {}\n\n"]

    asyncio.run(run())


def test_stop_calls_runner_stop_endpoint() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49202")
        result = await proxy.stop("app-1", "s1")
        assert result == {"ok": True}
        assert client.json_calls == [("POST", "http://127.0.0.1:49202", "/sessions/s1/stop", None)]

    asyncio.run(run())


def test_list_and_get_route_to_runner() -> None:
    async def run() -> None:
        proxy, _, client = _proxy("127.0.0.1:49203")
        await proxy.list_sessions("app-1")
        await proxy.get_messages("app-1", "s1")
        assert client.json_calls == [
            ("GET", "http://127.0.0.1:49203", "/sessions", None),
            ("GET", "http://127.0.0.1:49203", "/sessions/s1/messages", None),
        ]

    asyncio.run(run())


def test_missing_endpoint_raises_not_reachable() -> None:
    async def run() -> None:
        proxy, _, _ = _proxy(endpoint=None)
        try:
            [c async for c in proxy.stream_sse("app-1", "s1", {})]
        except RunnerNotReachableError:
            pass
        else:
            raise AssertionError("expected RunnerNotReachableError when endpoint is unknown")

    asyncio.run(run())

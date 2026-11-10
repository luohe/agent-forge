"""Contract tests for the Node → console HTTP registration client (ADR-1)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from core.agent_sdk.adapters.http_node_registrar import HttpNodeRegistrar, NodeRegistrationError

URL = "http://console.internal:5001"
TOKEN = "test-control-token"


def _client(*responses: httpx.Response) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return queue.pop(0) if queue else httpx.Response(204)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def _registrar(client: httpx.Client) -> HttpNodeRegistrar:
    return HttpNodeRegistrar(control_plane_url=URL, control_token=TOKEN, client=client)


def test_register_posts_identity_with_bearer_token() -> None:
    client, seen = _client(httpx.Response(204))
    asyncio.run(_registrar(client).register("node-a", "http://10.0.0.1:8100"))

    assert len(seen) == 1
    request = seen[0]
    assert request.url.path == "/console/api/agent-nodes/register"
    assert request.method == "POST"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {"node_id": "node-a", "internal_url": "http://10.0.0.1:8100"}


def test_register_retries_transient_failure_then_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)
    client, seen = _client(
        httpx.Response(503, text="console booting"),
        httpx.Response(204),
    )
    asyncio.run(_registrar(client).register("node-a", "http://10.0.0.1:8100"))
    assert len(seen) == 2


def test_register_raises_after_retry_budget(monkeypatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)

    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = httpx.Client(transport=httpx.MockTransport(fail))
    with pytest.raises(NodeRegistrationError):
        asyncio.run(_registrar(client).register("node-a", "http://10.0.0.1:8100"))


def test_register_4xx_surfaces(monkeypatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", _instant_sleep)
    client, seen = _client(httpx.Response(401, text="bad token"))
    with pytest.raises(NodeRegistrationError, match="status=401"):
        asyncio.run(_registrar(client).register("node-a", "http://10.0.0.1:8100"))


def test_requires_control_plane_url() -> None:
    with pytest.raises(ValueError):
        HttpNodeRegistrar(control_plane_url="", control_token=TOKEN)


async def _instant_sleep(_seconds: float) -> None:
    return None


def test_default_client_constructs_with_valid_timeout() -> None:
    """回归：缺省构造曾传 connect/read 双参 httpx.Timeout（无 default）直接 ValueError。"""
    registrar = HttpNodeRegistrar(control_plane_url="http://console.internal", control_token=TOKEN)
    registrar._client.close()

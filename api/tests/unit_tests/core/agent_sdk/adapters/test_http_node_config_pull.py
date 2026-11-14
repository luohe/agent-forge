"""Tests for the Node -> console config-pull client (agent-node-logical-binding).

``pull()`` never raises: network errors, 4xx and malformed bodies degrade to
``None`` so the caller keeps its in-memory copy of the last config (ADR-2).
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from core.agent_sdk.adapters.http_node_config_pull import NodeConfigPuller, PulledSelfConfig

URL = "http://console.internal:5001"
TOKEN = "test-control-token"

BOUND_BODY = {
    "bound": True,
    "logical_node_id": "prod-a",
    "service_state": "serving",
    "platform_config": {
        "model_proxy_logical_model": "claude-sonnet-5-5",
        "workspace_file_max_bytes": 15728640,
        "app_default_layer_size": "10G",
    },
}


def _puller(client: httpx.Client, physical_node_id: str = "phys-a") -> NodeConfigPuller:
    return NodeConfigPuller(
        control_plane_url=URL,
        control_token=TOKEN,
        physical_node_id=physical_node_id,
        client=client,
    )


def _client(handler) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def wrap(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(wrap)), seen


def test_pull_gets_self_config_endpoint_with_query_and_bearer() -> None:
    client, seen = _client(lambda _request: httpx.Response(200, json={"bound": False}))

    result = asyncio.run(_puller(client).pull())

    assert result == PulledSelfConfig(bound=False)
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "GET"
    assert request.url.path == "/console/api/agent-nodes/self-config"
    assert request.url.params["physical_node_id"] == "phys-a"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"


def test_pull_parses_bound_config() -> None:
    client, _seen = _client(lambda _request: httpx.Response(200, json=BOUND_BODY))

    result = asyncio.run(_puller(client).pull())

    assert isinstance(result, PulledSelfConfig)
    assert result.bound is True
    assert result.logical_node_id == "prod-a"
    assert result.service_state == "serving"
    assert result.platform_config == BOUND_BODY["platform_config"]


def test_pull_parses_unbound_config() -> None:
    client, _seen = _client(lambda _request: httpx.Response(200, json={"bound": False}))

    result = asyncio.run(_puller(client).pull())

    assert result == PulledSelfConfig(bound=False)


def test_pull_degrades_to_none_on_401() -> None:
    client, _seen = _client(lambda _request: httpx.Response(401, text="bad token"))

    result = asyncio.run(_puller(client).pull())

    assert result is None


def test_pull_degrades_to_none_on_network_error() -> None:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client, _seen = _client(fail)

    result = asyncio.run(_puller(client).pull())

    assert result is None


def test_pull_degrades_to_none_on_malformed_body() -> None:
    client, _seen = _client(lambda _request: httpx.Response(200, content=b"{not json"))

    result = asyncio.run(_puller(client).pull())

    assert result is None


def test_pull_degrades_to_none_on_non_object_body() -> None:
    client, _seen = _client(lambda _request: httpx.Response(200, json=["not", "an", "object"]))

    result = asyncio.run(_puller(client).pull())

    assert result is None


def test_requires_control_plane_url() -> None:
    with pytest.raises(ValueError):
        NodeConfigPuller(control_plane_url="", control_token=TOKEN, physical_node_id="phys-a")


def test_requires_control_token() -> None:
    with pytest.raises(ValueError):
        NodeConfigPuller(control_plane_url=URL, control_token="", physical_node_id="phys-a")


def test_requires_physical_node_id() -> None:
    with pytest.raises(ValueError):
        NodeConfigPuller(control_plane_url=URL, control_token=TOKEN, physical_node_id="")


def test_default_client_constructs_with_valid_timeout() -> None:
    puller = NodeConfigPuller(control_plane_url=URL, control_token=TOKEN, physical_node_id="phys-a")
    puller._client.close()

"""Tests for the Node-side console binding cache (agent-node-db-decouple ADR-2).

The httpx transport is mocked; tests pin the wire contract (URL, query params,
Bearer auth), the in-memory cache semantics (hit, generation eviction,
singleflight), echo validation and fail-closed error mapping.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.console_binding import (
    ConsoleBindingCache,
    ConsoleCredentialRepository,
    ConsoleRuntimeModelResolver,
)
from core.agent_sdk.node.model_proxy.contracts import RuntimeModel, RuntimePhysicalIdentity
from core.agent_sdk.node.model_proxy.errors import RuntimeModelUnavailableError, UnsafeEndpointError

IDENTITY = RuntimePhysicalIdentity(
    node_id="node-a",
    app_id="app-1",
    runtime_role=RuntimeRole.PREVIEW,
    instance_id="inst-1",
    generation=7,
)


def _binding_payload(identity: RuntimePhysicalIdentity = IDENTITY, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "generation": identity.generation,
        "runtime_role": identity.runtime_role.value,
        "tenant_id": "tenant-1",
        "app_id": identity.app_id,
        "agent_id": "agent-1",
        "instance_id": identity.instance_id,
        "snapshot_id": "snapshot-1",
        "snapshot_fingerprint": "fingerprint",
        "provider": "langgenius/anthropic/anthropic",
        "model": "claude-sonnet-4",
        "credential_type": "provider",
        "credential_ref": "cred-1",
        "credential": {
            "api_key": "sk-live",
            "litellm_provider": "anthropic",
            "api_base": "https://gateway.example",
        },
    }
    payload.update(overrides)
    return payload


def _cache(handler) -> tuple[ConsoleBindingCache, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(record))
    cache = ConsoleBindingCache(control_plane_url="http://console.internal", control_token="token-x", client=client)
    return cache, requests


def _ok(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=_binding_payload())


def test_resolve_pulls_binding_once_and_caches_it() -> None:
    cache, requests = _cache(_ok)
    resolver = ConsoleRuntimeModelResolver(cache)

    first = asyncio.run(resolver.resolve(IDENTITY))
    second = asyncio.run(resolver.resolve(IDENTITY))

    assert first is second
    assert first.model == "claude-sonnet-4"
    assert first.provider == "langgenius/anthropic/anthropic"
    assert first.snapshot_fingerprint == "fingerprint"
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == "/console/api/agent-nodes/bindings/inst-1"
    assert dict(request.url.params) == {
        "node_id": "node-a",
        "app_id": "app-1",
        "runtime_role": "preview",
        "generation": "7",
    }
    assert request.headers["authorization"] == "Bearer token-x"


def test_credential_is_served_from_the_warm_cache_only() -> None:
    cache, _ = _cache(_ok)
    repository = ConsoleCredentialRepository(cache)
    resolver = ConsoleRuntimeModelResolver(cache)

    cold = RuntimeModel(
        tenant_id="tenant-1",
        app_id="app-1",
        agent_id="agent-1",
        runtime_role=RuntimeRole.PREVIEW,
        instance_id="inst-1",
        generation=7,
        snapshot_id="snapshot-1",
        snapshot_fingerprint="fingerprint",
        provider="langgenius/anthropic/anthropic",
        model="claude-sonnet-4",
        credential_type="provider",
        credential_ref="cred-1",
    )
    with pytest.raises(RuntimeModelUnavailableError, match="not cached"):
        asyncio.run(repository.resolve(cold))

    runtime = asyncio.run(resolver.resolve(IDENTITY))
    credential = asyncio.run(repository.resolve(runtime))

    assert credential.api_key == "sk-live"
    assert credential.litellm_provider == "anthropic"
    assert credential.api_base == "https://gateway.example"
    # 旧 payload（无 extra_headers 字段）按 None 处理——non-breaking。
    assert credential.extra_headers is None


def test_binding_credential_extra_headers_are_parsed() -> None:
    cache, _ = _cache(
        lambda _request: httpx.Response(
            200,
            json=_binding_payload(
                credential={
                    "api_key": "sk-live",
                    "litellm_provider": "openai",
                    "api_base": "https://gw.example/v1",
                    "extra_headers": {"APP-Code": "Dify2025"},
                }
            ),
        )
    )
    runtime = asyncio.run(ConsoleRuntimeModelResolver(cache).resolve(IDENTITY))
    credential = asyncio.run(ConsoleCredentialRepository(cache).resolve(runtime))

    assert credential.extra_headers == {"APP-Code": "Dify2025"}


def test_binding_rejects_malformed_extra_headers() -> None:
    cache, _ = _cache(
        lambda _request: httpx.Response(
            200,
            json=_binding_payload(
                credential={
                    "api_key": "sk-live",
                    "litellm_provider": "openai",
                    "api_base": None,
                    "extra_headers": ["not-a-dict"],
                }
            ),
        )
    )
    with pytest.raises(RuntimeModelUnavailableError):
        asyncio.run(ConsoleRuntimeModelResolver(cache).resolve(IDENTITY))


@pytest.mark.parametrize("status", [404, 409, 500])
def test_pull_failures_are_fail_closed(status: int) -> None:
    cache, _ = _cache(lambda _request: httpx.Response(status, json={"error": "nope"}))
    resolver = ConsoleRuntimeModelResolver(cache)

    with pytest.raises(RuntimeModelUnavailableError):
        asyncio.run(resolver.resolve(IDENTITY))


def test_network_errors_are_fail_closed() -> None:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    cache, _ = _cache(fail)
    resolver = ConsoleRuntimeModelResolver(cache)

    with pytest.raises(RuntimeModelUnavailableError, match="control plane unreachable"):
        asyncio.run(resolver.resolve(IDENTITY))


def test_newer_generation_evicts_stale_instance_entries() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        generation = int(request.url.params["generation"])
        calls.append(generation)
        return httpx.Response(200, json=_binding_payload(IDENTITY, generation=generation))

    cache, _ = _cache(handler)
    resolver = ConsoleRuntimeModelResolver(cache)
    repository = ConsoleCredentialRepository(cache)

    stale = asyncio.run(resolver.resolve(IDENTITY))
    current = asyncio.run(
        resolver.resolve(RuntimePhysicalIdentity("node-a", "app-1", RuntimeRole.PREVIEW, "inst-1", 8))
    )

    assert calls == [7, 8]
    assert current.generation == 8
    assert asyncio.run(repository.resolve(current)).api_key == "sk-live"
    with pytest.raises(RuntimeModelUnavailableError, match="not cached"):
        asyncio.run(repository.resolve(stale))


def test_concurrent_misses_pull_exactly_once() -> None:
    hits = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        time.sleep(0.02)
        return httpx.Response(200, json=_binding_payload())

    cache, _ = _cache(handler)
    resolver = ConsoleRuntimeModelResolver(cache)

    async def fanout():
        return await asyncio.gather(*(resolver.resolve(IDENTITY) for _ in range(8)))

    results = asyncio.run(fanout())

    assert hits == 1
    assert all(result is results[0] for result in results)


@pytest.mark.parametrize(
    "overrides",
    [
        {"instance_id": "inst-2"},
        {"generation": 8},
        {"app_id": "app-2"},
        {"runtime_role": "published"},
    ],
)
def test_identity_echo_mismatch_is_rejected(overrides: dict[str, Any]) -> None:
    cache, _ = _cache(lambda _request: httpx.Response(200, json=_binding_payload(IDENTITY, **overrides)))
    resolver = ConsoleRuntimeModelResolver(cache)

    with pytest.raises(RuntimeModelUnavailableError, match="echo mismatch"):
        asyncio.run(resolver.resolve(IDENTITY))


@pytest.mark.parametrize(
    "payload",
    [
        ["not", "a", "dict"],
        _binding_payload(credential=None),
        {key: value for key, value in _binding_payload().items() if key != "model"},
    ],
)
def test_invalid_bindings_are_rejected(payload: Any) -> None:
    cache, _ = _cache(lambda _request: httpx.Response(200, json=payload))
    resolver = ConsoleRuntimeModelResolver(cache)

    with pytest.raises(RuntimeModelUnavailableError):
        asyncio.run(resolver.resolve(IDENTITY))


def test_unsafe_api_base_is_rejected_ssrf() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        payload = _binding_payload(
            credential={"api_key": "sk", "litellm_provider": "anthropic", "api_base": "http://10.0.0.7:11434/v1"}
        )
        return httpx.Response(200, json=payload)

    cache, _ = _cache(handler)
    resolver = ConsoleRuntimeModelResolver(cache)

    with pytest.raises(UnsafeEndpointError, match="unsafe"):
        asyncio.run(resolver.resolve(IDENTITY))


def test_cache_requires_control_plane_url_and_token() -> None:
    with pytest.raises(ValueError, match="CONTROL_PLANE_URL"):
        ConsoleBindingCache(control_plane_url="", control_token="token-x")
    with pytest.raises(ValueError, match="CONTROL_TOKEN"):
        ConsoleBindingCache(control_plane_url="http://console.internal", control_token="")


def test_default_client_constructs_with_valid_timeout() -> None:
    """回归：缺省构造曾传 connect/read 双参 httpx.Timeout（无 default）直接 ValueError，
    节点进程启动即崩。缺省 client 分支必须可构造。"""
    cache = ConsoleBindingCache(control_plane_url="http://console.internal", control_token="token-x")
    cache._client.close()

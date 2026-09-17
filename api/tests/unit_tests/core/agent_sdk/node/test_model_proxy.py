from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.node.model_proxy.contracts import (
    AnthropicCredential,
    RuntimeModel,
    RuntimePhysicalIdentity,
    RuntimeRole,
)
from core.agent_sdk.node.model_proxy.errors import ProviderTimeoutError
from core.agent_sdk.node.model_proxy.http_surface import create_model_proxy_app
from core.agent_sdk.node.model_proxy.identity import DockerContainerIdentityResolver
from core.agent_sdk.node.model_proxy.litellm_adapter import LiteLLMAnthropicAdapter


def _physical() -> RuntimePhysicalIdentity:
    return RuntimePhysicalIdentity("node-a", "app-1", RuntimeRole.PREVIEW, "instance-1", 3)


def _runtime() -> RuntimeModel:
    return RuntimeModel(
        "tenant-1",
        "app-1",
        "agent-1",
        RuntimeRole.PREVIEW,
        "instance-1",
        3,
        "snapshot-1",
        "fingerprint",
        "langgenius/anthropic/anthropic",
        "claude-sonnet-4",
        "provider",
        "cred-1",
    )


class FakeContainers:
    def __init__(self, containers):
        self.items = containers
        self.by_id = {container.id: container for container in containers}
        self.calls = 0

    def list(self, **_kwargs):
        self.calls += 1
        return self.items

    def get(self, container_id):
        return self.by_id[container_id]


def _container(cid="cid", ip="172.22.0.3", endpoint="endpoint"):
    return SimpleNamespace(
        id=cid,
        labels={
            "agentforge-app": "app-1",
            "agentforge-runtime-role": "preview",
            "agentforge-instance-id": "instance-1",
            "agentforge-runtime-generation": "3",
        },
        attrs={
            "State": {"Status": "running"},
            "NetworkSettings": {"Networks": {"agent-model": {"IPAddress": ip, "EndpointID": endpoint}}},
        },
        reload=lambda: None,
    )


def test_identity_cache_revalidates_endpoint_and_rejects_ip_reuse() -> None:
    async def run():
        containers = FakeContainers([_container()])
        resolver = DockerContainerIdentityResolver(
            client=SimpleNamespace(containers=containers), network="agent-model", node_id="node-a"
        )
        assert await resolver.resolve("172.22.0.3") == _physical()
        containers.by_id["cid"].attrs["NetworkSettings"]["Networks"]["agent-model"]["EndpointID"] = "reused"
        containers.items = []
        try:
            await resolver.resolve("172.22.0.3")
        except LookupError:
            pass
        else:
            raise AssertionError("reused IP must fail closed")

    asyncio.run(run())


def test_litellm_adapter_overrides_route_and_streams_standard_sse() -> None:
    observed = {}

    class Stream:
        closed = False

        def __aiter__(self):
            async def values():
                yield {"type": "message_start", "message": {"id": "m"}}
                yield b'{"type":"message_stop"}'

            return values()

        async def aclose(self):
            self.closed = True

    stream = Stream()

    async def call(**kwargs):
        observed.update(kwargs)
        return stream

    async def run():
        adapter = LiteLLMAnthropicAdapter(call=call)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=AnthropicCredential("secret"),
            payload={"model": "attacker", "max_tokens": 10, "messages": [], "stream": True},
        )
        assert b"".join([chunk async for chunk in response.iter_sse()]) == (
            b'data: {"type":"message_start","message":{"id":"m"}}\n\ndata: {"type":"message_stop"}\n\n'
        )
        assert stream.closed

    asyncio.run(run())
    assert observed["model"] == "claude-sonnet-4"
    assert observed["custom_llm_provider"] == "anthropic"
    assert observed["api_key"] == "secret"


def test_litellm_adapter_times_out_first_response_and_releases_limits() -> None:
    calls = 0

    async def call(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMAnthropicAdapter(
            max_concurrency=1,
            max_identity_concurrency=1,
            first_response_timeout_seconds=0.01,
            call=call,
        )
        with pytest.raises(ProviderTimeoutError):
            await adapter.messages(
                runtime=_runtime(), credential=AnthropicCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        response = await adapter.messages(
            runtime=_runtime(), credential=AnthropicCredential("secret"), payload={"max_tokens": 1, "messages": []}
        )
        assert await response.json_body() == {"id": "msg", "type": "message"}
        await response.close()

    asyncio.run(run())


def test_litellm_adapter_releases_limits_when_first_call_is_cancelled() -> None:
    entered = asyncio.Event()

    async def call(**_kwargs):
        entered.set()
        await asyncio.Event().wait()

    async def run():
        adapter = LiteLLMAnthropicAdapter(max_concurrency=1, max_identity_concurrency=1, call=call)
        task = asyncio.create_task(
            adapter.messages(
                runtime=_runtime(), credential=AnthropicCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert adapter._global._value == 1
        assert adapter._identities == {}

    asyncio.run(run())


def test_litellm_adapter_keeps_shared_identity_semaphore_until_all_requests_close() -> None:
    async def call(**_kwargs):
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMAnthropicAdapter(call=call)
        first, second = await asyncio.gather(
            adapter.messages(
                runtime=_runtime(),
                credential=AnthropicCredential("secret"),
                payload={"max_tokens": 1, "messages": []},
            ),
            adapter.messages(
                runtime=_runtime(),
                credential=AnthropicCredential("secret"),
                payload={"max_tokens": 1, "messages": []},
            ),
        )
        assert len(adapter._identities) == 1
        await first.close()
        assert len(adapter._identities) == 1
        await second.close()
        assert adapter._identities == {}

    asyncio.run(run())


def test_litellm_adapter_reclaims_identity_semaphore_after_each_generation() -> None:
    async def call(**_kwargs):
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMAnthropicAdapter(call=call)
        for generation in range(20):
            runtime = _runtime()
            runtime = RuntimeModel(
                runtime.tenant_id,
                runtime.app_id,
                runtime.agent_id,
                runtime.runtime_role,
                runtime.instance_id,
                generation,
                runtime.snapshot_id,
                runtime.snapshot_fingerprint,
                runtime.provider,
                runtime.model,
                runtime.credential_type,
                runtime.credential_ref,
            )
            response = await adapter.messages(
                runtime=runtime,
                credential=AnthropicCredential("secret"),
                payload={"max_tokens": 1, "messages": []},
            )
            await response.close()
            assert adapter._identities == {}

    asyncio.run(run())


def test_http_proxy_enforces_stream_idle_and_size_limits() -> None:
    class Identity:
        async def resolve(self, source_ip):
            return _physical()

    class Model:
        async def resolve(self, identity):
            return _runtime()

    class Credentials:
        async def resolve(self, runtime):
            return AnthropicCredential("secret")

    class SlowStream:
        async def __aiter__(self):
            await asyncio.sleep(0.05)
            yield {"type": "message_stop"}

        async def aclose(self):
            pass

    async def call(**kwargs):
        return SlowStream()

    async def run():
        app = create_model_proxy_app(
            identity_resolver=Identity(),
            model_resolver=Model(),
            credential_repository=Credentials(),
            adapter=LiteLLMAnthropicAdapter(call=call),
            request_body_limit_bytes=1024,
            stream_timeout_seconds=0.01,
            response_limit_bytes=16,
            stream_event_limit_bytes=8,
        )
        async with TestClient(TestServer(app)) as client:
            response = await client.post(
                "/v1/messages", json={"model": "logical", "max_tokens": 1, "messages": [], "stream": True}
            )
            assert response.status == 200
            assert await response.read() == b""

    asyncio.run(run())


def test_http_proxy_uses_peer_identity_and_rejects_server_kwargs() -> None:
    class Identity:
        async def resolve(self, source_ip):
            assert source_ip == "127.0.0.1"
            return _physical()

    class Model:
        async def resolve(self, identity):
            return _runtime()

    class Credentials:
        async def resolve(self, runtime):
            return AnthropicCredential("secret")

    async def call(**kwargs):
        return {"id": "msg", "type": "message"}

    async def run():
        app = create_model_proxy_app(
            identity_resolver=Identity(),
            model_resolver=Model(),
            credential_repository=Credentials(),
            adapter=LiteLLMAnthropicAdapter(call=call),
            request_body_limit_bytes=1024,
        )
        async with TestClient(TestServer(app)) as client:
            ok = await client.post("/v1/messages", json={"model": "logical", "max_tokens": 1, "messages": []})
            assert ok.status == 200
            assert (await ok.json())["id"] == "msg"
            bad = await client.post(
                "/v1/messages", json={"model": "x", "max_tokens": 1, "messages": [], "api_key": "stolen"}
            )
            assert bad.status == 400
            forged = await client.post(
                "/v1/messages",
                json={"model": "x", "max_tokens": 1, "messages": []},
                headers={"X-Forwarded-For": "1.2.3.4"},
            )
            assert forged.status == 400

    asyncio.run(run())

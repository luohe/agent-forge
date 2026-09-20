from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.node.model_proxy.adapters.docker_identity import DockerContainerIdentityResolver
from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
from core.agent_sdk.node.model_proxy.adapters.ssrf_litellm import SSRFLiteLLMAsyncHTTPHandler
from core.agent_sdk.node.model_proxy.contracts import (
    ProviderCredential,
    ProviderRoute,
    RuntimeModel,
    RuntimePhysicalIdentity,
    RuntimeRole,
)
from core.agent_sdk.node.model_proxy.errors import (
    ProviderAuthenticationError,
    ProviderOverloadedError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    UnsafeEndpointError,
)
from core.agent_sdk.node.model_proxy.http_surface import create_model_proxy_app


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


def test_ssrf_litellm_handler_builds_forced_proxy_client(monkeypatch) -> None:
    captured = {}

    class Client:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        async def aclose(self):
            pass

    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.httpx.AsyncClient", Client)
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_ALL_URL", "http://proxy:3128"
    )
    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_HTTP_URL", None)
    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_HTTPS_URL", None)
    handler = SSRFLiteLLMAsyncHTTPHandler(ssl_verify=False)
    assert captured["proxy"] == "http://proxy:3128"
    assert captured["verify"] is False
    assert captured["trust_env"] is False
    assert captured["follow_redirects"] is False
    assert isinstance(captured["limits"], httpx.Limits)
    asyncio.run(handler.close())


def test_ssrf_litellm_handler_builds_scheme_mounts_and_reuses_factory_on_retry(monkeypatch) -> None:
    clients = []

    class Client:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.calls = 0
            clients.append(self)

        def build_request(self, method, url, **kwargs):
            return httpx.Request(method, url)

        async def send(self, request, **kwargs):
            self.calls += 1
            if len(clients) == 1:
                raise httpx.ConnectError("stale", request=request)
            return httpx.Response(200, request=request)

        async def aclose(self):
            pass

    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.httpx.AsyncClient", Client)
    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_ALL_URL", None)
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_HTTP_URL", "http://proxy:3128"
    )
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_HTTPS_URL", "http://proxy:3128"
    )

    async def run():
        handler = SSRFLiteLLMAsyncHTTPHandler(ssl_verify=True)
        assert set(clients[0].kwargs["mounts"]) == {"http://", "https://"}
        response = await handler.post("https://provider.example/v1/messages", json={})
        assert response.status_code == 200
        assert len(clients) == 2
        assert set(clients[1].kwargs["mounts"]) == {"http://", "https://"}
        await handler.close()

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
        adapter = LiteLLMMessagesAdapter(call=call)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential("secret"),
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


@pytest.mark.parametrize(
    ("route", "expected_call"),
    [(ProviderRoute.CHAT_COMPLETIONS, "chat"), (ProviderRoute.RESPONSES, "responses")],
)
def test_litellm_adapter_routes_each_protocol_per_call(route, expected_call) -> None:
    observed: dict[str, object] = {}

    async def default_call(**_kwargs):
        raise AssertionError("native Anthropic call must not be used")

    async def chat_call(**kwargs):
        observed.update(call="chat", kwargs=kwargs)
        return {"type": "message", "id": "chat"}

    async def responses_call(**kwargs):
        observed.update(call="responses", kwargs=kwargs)
        return {"type": "message", "id": "responses"}

    async def run():
        adapter = LiteLLMMessagesAdapter(chat_call=chat_call, responses_call=responses_call)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential(
                "secret",
                "openai",
                provider_options={"organization": "org"},
                route=route,
            ),
            payload={"model": "attacker", "max_tokens": 10, "messages": [], "stream": False},
        )
        await response.close()

    asyncio.run(run())
    assert observed["call"] == expected_call
    kwargs = observed["kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["model"] == "claude-sonnet-4"
    assert kwargs["custom_llm_provider"] == "openai"
    assert kwargs["api_key"] == "secret"
    assert kwargs["organization"] == "org"


def test_litellm_adapter_injects_shared_client_and_requires_proxy_for_custom_endpoint() -> None:
    observed = {}

    class Handler:
        def __init__(self, proxy_configured: bool) -> None:
            self.proxy_configured = proxy_configured

        async def close(self) -> None:
            pass

    async def call(**kwargs):
        observed.update(kwargs)
        return {"id": "msg", "type": "message"}

    async def run():
        handler = Handler(proxy_configured=True)
        adapter = LiteLLMMessagesAdapter(call=call, http_handler=handler)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential("secret", api_base="https://gateway.example/v1"),
            payload={"max_tokens": 1, "messages": []},
        )
        await response.close()
        assert observed["client"] is handler

        blocked = LiteLLMMessagesAdapter(call=call, http_handler=Handler(proxy_configured=False))
        with pytest.raises(UnsafeEndpointError):
            await blocked.messages(
                runtime=_runtime(),
                credential=ProviderCredential("secret", api_base="https://gateway.example/v1"),
                payload={"max_tokens": 1, "messages": []},
            )

        official = LiteLLMMessagesAdapter(call=call)
        response = await official.messages(
            runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
        )
        await response.close()

    asyncio.run(run())


def test_litellm_adapter_maps_litellm_timeout_without_eager_runtime_import() -> None:
    async def call(**_kwargs):
        import litellm

        raise litellm.Timeout("provider timed out", model="claude-sonnet-4", llm_provider="anthropic")

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        with pytest.raises(ProviderTimeoutError):
            await adapter.messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )

    asyncio.run(run())


@pytest.mark.parametrize(
    ("exception_name", "expected_error"),
    [
        ("BadRequestError", ProviderRequestError),
        ("AuthenticationError", ProviderAuthenticationError),
        ("PermissionDeniedError", ProviderPermissionError),
        ("RateLimitError", ProviderRateLimitError),
        ("ServiceUnavailableError", ProviderOverloadedError),
    ],
)
def test_litellm_adapter_maps_real_provider_exceptions(exception_name, expected_error) -> None:
    async def call(**_kwargs):
        import litellm

        exception_type = getattr(litellm, exception_name)
        kwargs = {"message": "upstream failed", "model": "claude", "llm_provider": "anthropic"}
        if exception_name == "PermissionDeniedError":
            kwargs["response"] = httpx.Response(403, request=httpx.Request("POST", "https://example.invalid"))
        raise exception_type(**kwargs)

    async def run():
        with pytest.raises(expected_error):
            await LiteLLMMessagesAdapter(call=call).messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )

    asyncio.run(run())


def test_litellm_adapter_times_out_first_response_and_releases_limits() -> None:
    calls = 0

    async def call(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMMessagesAdapter(
            max_concurrency=1,
            max_identity_concurrency=1,
            first_response_timeout_seconds=0.01,
            call=call,
        )
        with pytest.raises(ProviderTimeoutError):
            await adapter.messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        response = await adapter.messages(
            runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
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
        adapter = LiteLLMMessagesAdapter(max_concurrency=1, max_identity_concurrency=1, call=call)
        task = asyncio.create_task(
            adapter.messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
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
        adapter = LiteLLMMessagesAdapter(call=call)
        first, second = await asyncio.gather(
            adapter.messages(
                runtime=_runtime(),
                credential=ProviderCredential("secret"),
                payload={"max_tokens": 1, "messages": []},
            ),
            adapter.messages(
                runtime=_runtime(),
                credential=ProviderCredential("secret"),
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
        adapter = LiteLLMMessagesAdapter(call=call)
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
                credential=ProviderCredential("secret"),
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
            return ProviderCredential("secret")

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
            adapter=LiteLLMMessagesAdapter(call=call),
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
            body = await response.read()
            assert b"event: error" in body
            assert b"model_provider_timeout" in body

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
            return ProviderCredential("secret")

    async def call(**kwargs):
        return {"id": "msg", "type": "message"}

    async def run():
        app = create_model_proxy_app(
            identity_resolver=Identity(),
            model_resolver=Model(),
            credential_repository=Credentials(),
            adapter=LiteLLMMessagesAdapter(call=call),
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
            unknown_top_level = await client.post(
                "/v1/messages", json={"model": "x", "max_tokens": 1, "messages": [], "unknown": True}
            )
            assert unknown_top_level.status == 400
            assert (await unknown_top_level.json())["error"]["type"] == "model_invalid_request"
            unknown_nested = await client.post(
                "/v1/messages",
                json={
                    "model": "x",
                    "max_tokens": 1,
                    "messages": [{"role": "user", "content": [{"type": "text", "text": "hi", "unknown": True}]}],
                },
            )
            assert unknown_nested.status == 400
            assert (await unknown_nested.json())["error"]["type"] == "model_invalid_request"
            forged = await client.post(
                "/v1/messages",
                json={"model": "x", "max_tokens": 1, "messages": []},
                headers={"X-Forwarded-For": "1.2.3.4"},
            )
            assert forged.status == 400

    asyncio.run(run())

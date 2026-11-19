from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.node.model_proxy.adapters.docker_identity import DockerContainerIdentityResolver
from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
from core.agent_sdk.node.model_proxy.adapters.ssrf_litellm import SSRFLiteLLMAsyncHTTPHandler
from core.agent_sdk.node.model_proxy.contracts import (
    ProviderCredential,
    RuntimeModel,
    RuntimePhysicalIdentity,
    RuntimeRole,
)
from core.agent_sdk.node.model_proxy.errors import (
    CredentialUnavailableError,
    IdentityResolutionError,
    InvalidModelRequestError,
    ModelCapabilityError,
    ProviderAuthenticationError,
    ProviderFailureError,
    ProviderOverloadedError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnsupportedError,
    RuntimeModelUnavailableError,
    UnsafeEndpointError,
)
from core.agent_sdk.node.model_proxy.http_surface import _error, create_model_proxy_app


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
        "langgenius/aihubmix/aihubmix",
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


class _SelfConfigStub:
    """Duck-typed NodeSelfConfig stand-in (logical-binding infra TRD §2 seam)."""

    def __init__(self, physical_node_id: str = "phys-1") -> None:
        self.physical_node_id = physical_node_id
        self.internal_url = "http://phys:8100"
        self.bound = False
        self.logical_node_id: str | None = None
        self.service_state: str | None = None
        self.platform_config: dict | None = None

    @property
    def effective_node_id(self) -> str:
        return self.logical_node_id if self.bound and self.logical_node_id else self.physical_node_id

    def bind(self, logical_node_id: str, platform_config: dict | None = None) -> None:
        self.bound = True
        self.logical_node_id = logical_node_id
        self.service_state = "serving"
        self.platform_config = platform_config


def test_identity_resolver_stamps_current_effective_node_id() -> None:
    # 绑定切换（物理 → 逻辑）后：缓存按旧身份的条目被重校验淘汰，
    # 新 resolve 重建的身份用当前 effective id（infra TRD §4）。
    async def run():
        holder = _SelfConfigStub()
        containers = FakeContainers([_container()])
        resolver = DockerContainerIdentityResolver(
            client=SimpleNamespace(containers=containers),
            network="agent-model",
            node_id=lambda: holder.effective_node_id,
        )
        resolved = await resolver.resolve("172.22.0.3")
        assert resolved.node_id == "phys-1"
        holder.bind("logical-a")
        switched = await resolver.resolve("172.22.0.3")
        assert switched.node_id == "logical-a"
        assert containers.calls >= 2

    asyncio.run(run())


def test_ssrf_litellm_handler_reads_proxy_urls_from_platform_config_provider(monkeypatch) -> None:
    captured: list[dict] = []

    class Client:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        async def aclose(self):
            pass

    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.httpx.AsyncClient", Client)
    monkeypatch.setenv("SSRF_PROXY_ALL_URL", "")
    monkeypatch.setenv("SSRF_PROXY_HTTP_URL", "")
    monkeypatch.setenv("SSRF_PROXY_HTTPS_URL", "")
    holder = _SelfConfigStub()
    holder.bind("logical-a", {"ssrf_proxy_all_url": "http://proxy-a:3128"})

    handler = SSRFLiteLLMAsyncHTTPHandler(ssl_verify=False, platform_config_provider=lambda: holder.platform_config)
    assert captured
    assert captured[-1]["proxy"] == "http://proxy-a:3128"
    assert handler.proxy_configured is True

    # config-pull 刷新后下一条请求走新代理地址（AC-3：请求路径读取）。
    holder.platform_config = {"ssrf_proxy_all_url": "http://proxy-b:3128"}
    captured.clear()
    handler = SSRFLiteLLMAsyncHTTPHandler(ssl_verify=False, platform_config_provider=lambda: holder.platform_config)
    assert captured[-1]["proxy"] == "http://proxy-b:3128"
    asyncio.run(handler.close())


def test_ssrf_litellm_handler_falls_back_to_env_when_unbound(monkeypatch) -> None:
    captured: list[dict] = []

    class Client:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        async def aclose(self):
            pass

    monkeypatch.setattr("core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.httpx.AsyncClient", Client)
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.ssrf_litellm.dify_config.SSRF_PROXY_ALL_URL", "http://env-proxy:3128"
    )
    holder = _SelfConfigStub()  # unbound: platform_config is None
    handler = SSRFLiteLLMAsyncHTTPHandler(ssl_verify=False, platform_config_provider=lambda: holder.platform_config)
    assert captured[-1]["proxy"] == "http://env-proxy:3128"
    asyncio.run(handler.close())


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
        # litellm>=1.109 checks `client.is_closed` before reusing/closing.
        is_closed = False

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
    assert observed["max_tokens"] == 10
    # ADR-3：APP-Code 不再硬编码注入；无凭据 extra_headers 时不产生该 kwargs。
    assert "extra_headers" not in observed
    assert observed["drop_params"] is True
    assert observed["num_retries"] == 0


def test_litellm_adapter_merges_credential_extra_headers_with_request_headers() -> None:
    observed: dict[str, object] = {}

    async def call(**kwargs):
        observed.update(kwargs)
        return {"type": "message", "id": "msg"}

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential("secret", extra_headers={"APP-Code": "Dify2025"}),
            payload={
                "max_tokens": 1,
                "messages": [],
                "extra_headers": {"anthropic-beta": "interleaved-thinking-2025-05-14"},
            },
        )
        await response.close()

    asyncio.run(run())
    # ADR-3：凭据 extra_headers（如网关 APP-Code）与请求头合并，键冲突凭据优先。
    assert observed["extra_headers"] == {
        "anthropic-beta": "interleaved-thinking-2025-05-14",
        "APP-Code": "Dify2025",
    }


def test_litellm_adapter_credential_headers_win_on_collision() -> None:
    observed: dict[str, object] = {}

    async def call(**kwargs):
        observed.update(kwargs)
        return {"type": "message", "id": "msg"}

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential("secret", extra_headers={"X-Gw": "credential"}),
            payload={"max_tokens": 1, "messages": [], "extra_headers": {"X-Gw": "payload"}},
        )
        await response.close()

    asyncio.run(run())
    assert observed["extra_headers"] == {"X-Gw": "credential"}


def test_litellm_adapter_leaves_token_limit_for_litellm_and_drops_unsupported_params() -> None:
    observed: dict[str, object] = {}

    async def call(**kwargs):
        observed.update(kwargs)
        return {"type": "message", "id": "msg"}

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        response = await adapter.messages(
            runtime=replace(_runtime(), model="GLM-5.2"),
            credential=ProviderCredential("secret", "openai"),
            payload={"max_tokens": 10, "messages": [], "thinking": {"type": "adaptive"}},
        )
        await response.close()

    asyncio.run(run())
    assert observed["custom_llm_provider"] == "openai"
    assert observed["max_tokens"] == 10
    assert "max_completion_tokens" not in observed
    assert observed["drop_params"] is True
    assert observed["num_retries"] == 0
    assert observed["thinking"] == {"type": "adaptive"}
    assert "client" not in observed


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


def test_litellm_adapter_binds_gemini_handler_and_openai_http_session() -> None:
    import litellm

    previous_session = litellm.aclient_session
    observed: dict[str, object] = {}
    session = object()

    class Handler:
        proxy_configured = True
        client = session

        async def close(self) -> None:
            pass

    async def call(**kwargs):
        observed.clear()
        observed.update(kwargs)
        observed["aclient_session"] = litellm.aclient_session
        return {"id": "msg", "type": "message"}

    async def run():
        handler = Handler()
        adapter = LiteLLMMessagesAdapter(call=call, http_handler=handler)
        gemini = await adapter.messages(
            runtime=replace(_runtime(), model="gemini-2.5-pro"),
            credential=ProviderCredential("secret", "gemini", api_base="https://gateway.example/gemini"),
            payload={"max_tokens": 1, "messages": []},
        )
        await gemini.close()
        assert observed["client"] is handler
        assert observed["custom_llm_provider"] == "gemini"
        assert observed["aclient_session"] is previous_session

        openai = await adapter.messages(
            runtime=replace(_runtime(), model="GLM-5.2"),
            credential=ProviderCredential("secret", "openai", api_base="https://gateway.example/v1"),
            payload={"max_tokens": 1, "messages": []},
        )
        await openai.close()
        assert "client" not in observed
        assert observed["custom_llm_provider"] == "openai"
        assert observed["aclient_session"] is session

    try:
        asyncio.run(run())
    finally:
        litellm.aclient_session = previous_session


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


def test_litellm_adapter_maps_generic_api_error_by_status_and_keeps_reason() -> None:
    async def call(**_kwargs):
        import litellm

        raise litellm.APIError(
            status_code=403,
            message="litellm.APIError: APIError: OpenAIException - 个人本月预算总额已用尽",
            llm_provider="openai",
            model="DeepSeek-V4-Pro-joybuilder",
        )

    async def run():
        with pytest.raises(ProviderPermissionError) as excinfo:
            await LiteLLMMessagesAdapter(call=call).messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        assert excinfo.value.detail == "个人本月预算总额已用尽"

    asyncio.run(run())


def test_litellm_adapter_bounds_and_sanitizes_upstream_detail() -> None:
    async def call(**_kwargs):
        import litellm

        raise litellm.APIError(
            status_code=500,
            message="litellm.APIError: boom -  some   padded\nreason " + ("x" * 500),
            llm_provider="openai",
            model="x",
        )

    async def run():
        with pytest.raises(ProviderFailureError) as excinfo:
            await LiteLLMMessagesAdapter(call=call).messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        detail = excinfo.value.detail
        assert detail is not None
        assert len(detail) == 160
        assert "some padded reason" in detail
        assert "\n" not in detail

    asyncio.run(run())


def test_litellm_adapter_times_out_first_response_and_accepts_the_next_call() -> None:
    calls = 0

    async def call(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMMessagesAdapter(first_response_timeout_seconds=0.01, call=call)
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


def test_litellm_adapter_resolves_callable_timeout_per_request() -> None:
    # AC-3: a provider callable (platform config refresh via config-pull) is
    # re-read on every messages() call — no adapter rebuild needed.
    timeout = 0.01

    async def call(**_kwargs):
        await asyncio.sleep(0.05)
        return {"id": "msg", "type": "message"}

    async def run():
        nonlocal timeout
        adapter = LiteLLMMessagesAdapter(first_response_timeout_seconds=lambda: timeout, call=call)
        with pytest.raises(ProviderTimeoutError):
            await adapter.messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        timeout = 30.0  # config-pull updated the platform value
        response = await adapter.messages(
            runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
        )
        assert await response.json_body() == {"id": "msg", "type": "message"}
        await response.close()

    asyncio.run(run())


def test_litellm_adapter_does_not_evaluate_callable_timeout_at_build_time() -> None:
    resolutions = 0

    def provider() -> float:
        nonlocal resolutions
        resolutions += 1
        return 30.0

    async def call(**_kwargs):
        return {"id": "msg", "type": "message"}

    async def run():
        adapter = LiteLLMMessagesAdapter(first_response_timeout_seconds=provider, call=call)
        assert resolutions == 0
        response = await adapter.messages(
            runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
        )
        assert resolutions == 1
        await response.close()

    asyncio.run(run())


def test_litellm_adapter_propagates_cancellation_of_the_provider_call() -> None:
    entered = asyncio.Event()

    async def call(**_kwargs):
        entered.set()
        await asyncio.Event().wait()

    async def run():
        adapter = LiteLLMMessagesAdapter(call=call)
        task = asyncio.create_task(
            adapter.messages(
                runtime=_runtime(), credential=ProviderCredential("secret"), payload={"max_tokens": 1, "messages": []}
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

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
            forwarded = await client.post(
                "/v1/messages",
                json={
                    "model": "x",
                    "max_tokens": 1,
                    "messages": [{"role": "user", "content": [{"type": "compaction", "content": "summary"}]}],
                    "future_field": True,
                },
            )
            assert forwarded.status == 200
            injected_headers = await client.post(
                "/v1/messages",
                json={"model": "x", "max_tokens": 1, "messages": [], "extra_headers": {"anthropic-beta": "x"}},
            )
            assert injected_headers.status == 400
            assert (await injected_headers.json())["error"]["type"] == "model_invalid_request"
            forged = await client.post(
                "/v1/messages",
                json={"model": "x", "max_tokens": 1, "messages": []},
                headers={"X-Forwarded-For": "1.2.3.4"},
            )
            assert forged.status == 400

    asyncio.run(run())


# --- TC-U1: forwarded header 变体（大小写、多值） ---
class _NoCall:
    async def resolve(self, *_args, **_kwargs):
        raise AssertionError("must not be called")


@pytest.mark.parametrize(
    "headers",
    [
        {"forwarded": "for=1.2.3.4"},
        {"X-Forwarded-For": "1.2.3.4"},
        {"X-Real-Ip": "1.2.3.4"},
        {"x-forwarded-for": "1.2.3.4, 5.6.7.8"},
        {"FORWARDED": "for=1.2.3.4;proto=https"},
    ],
)
def test_http_proxy_rejects_forwarded_header_variants(headers) -> None:
    async def call(**_kwargs):
        raise AssertionError("adapter must not be called")

    async def run():
        app = create_model_proxy_app(
            identity_resolver=_NoCall(),
            model_resolver=_NoCall(),
            credential_repository=_NoCall(),
            adapter=LiteLLMMessagesAdapter(call=call),
            request_body_limit_bytes=1024,
        )
        async with TestClient(TestServer(app)) as client:
            response = await client.post(
                "/v1/messages", json={"model": "x", "max_tokens": 1, "messages": []}, headers=headers
            )
            assert response.status == 400
            assert (await response.json())["error"]["type"] == "model_invalid_request"

    asyncio.run(run())


def test_forward_protocol_headers_copies_only_anthropic_beta() -> None:
    from core.agent_sdk.node.model_proxy.http_surface import _forward_protocol_headers

    payload: dict = {}
    _forward_protocol_headers(
        SimpleNamespace(headers={"anthropic-beta": " prompt-caching-2024-07-31 ", "authorization": "secret"}),
        payload,
    )
    assert payload == {"extra_headers": {"anthropic-beta": "prompt-caching-2024-07-31"}}

    with pytest.raises(InvalidModelRequestError):
        _forward_protocol_headers(SimpleNamespace(headers={"anthropic-beta": "a\nb"}), {})


# --- TC-U2: 缺失 transport peer 返回 401 ---
def test_http_proxy_rejects_missing_transport_peer() -> None:
    async def call(**_kwargs):
        raise AssertionError("adapter must not be called")

    async def run():
        from core.agent_sdk.node.model_proxy import http_surface

        request = SimpleNamespace(headers={}, transport=None, app={})
        response = await http_surface._messages(request)
        assert response.status == 401
        assert json.loads(response.body)["error"]["type"] == "model_runtime_identity_unavailable"

    asyncio.run(run())


# --- TC-U7: 默认路径调用前收紧 LiteLLM SDK ---
def test_litellm_adapter_configures_sdk_before_default_call(monkeypatch) -> None:
    import os

    import litellm

    captured = {}

    class FakeStream:
        async def __aiter__(self):
            async def values():
                yield b'{"type":"message_stop"}'

            return values()

        async def aclose(self):
            pass

    async def fake_anthropic_messages(**kwargs):
        captured["suppress_debug_info"] = litellm.suppress_debug_info
        captured["redact_messages_in_exceptions"] = litellm.redact_messages_in_exceptions
        captured["use_chat_completions"] = litellm.use_chat_completions_url_for_anthropic_messages
        captured["num_retries"] = kwargs["num_retries"]
        return FakeStream()

    monkeypatch.setattr(litellm, "anthropic_messages", fake_anthropic_messages)

    async def run():
        adapter = LiteLLMMessagesAdapter(call=None)
        response = await adapter.messages(
            runtime=_runtime(),
            credential=ProviderCredential("secret"),
            payload={"max_tokens": 1, "messages": [], "stream": True},
        )
        await response.close()

    asyncio.run(run())
    assert os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] == "true"
    assert os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] == "true"
    assert captured["suppress_debug_info"] is True
    assert captured["redact_messages_in_exceptions"] is True
    assert captured["use_chat_completions"] is True
    assert captured["num_retries"] == 0


def test_send_model_message_rejects_non_aihubmix_provider() -> None:
    from core.agent_sdk.node.model_proxy.use_case import SendModelMessage

    class Identity:
        async def resolve(self, _source_ip):
            return _physical()

    class RuntimeResolver:
        async def resolve(self, _identity):
            return replace(_runtime(), provider="langgenius/openai/openai")

    class Credentials:
        async def resolve(self, _runtime):
            raise AssertionError("credentials must not be read")

    class Adapter:
        async def messages(self, **_kwargs):
            raise AssertionError("litellm must not be called")

    async def run():
        use_case = SendModelMessage(
            identity_resolver=Identity(),
            model_resolver=RuntimeResolver(),
            credential_repository=Credentials(),
            adapter=Adapter(),
        )
        with pytest.raises(ProviderUnsupportedError):
            await use_case.execute(source_ip="127.0.0.1", payload={})

    asyncio.run(run())


# --- TC-U8: 错误响应不泄露敏感信息 ---
@pytest.mark.parametrize(
    "error_cls",
    [
        InvalidModelRequestError,
        IdentityResolutionError,
        RuntimeModelUnavailableError,
        CredentialUnavailableError,
        ProviderUnsupportedError,
        ModelCapabilityError,
        UnsafeEndpointError,
        ProviderRequestError,
        ProviderAuthenticationError,
        ProviderPermissionError,
        ProviderRateLimitError,
        ProviderTimeoutError,
        ProviderOverloadedError,
        ProviderFailureError,
    ],
)
def test_model_proxy_error_message_never_leaks_sensitive_detail(error_cls) -> None:
    error = error_cls("tenant-1 credential-abc https://secret.upstream/v1 raw-body-leak")
    response = _error(error)
    body = json.loads(response.body)
    assert body == {"type": "error", "error": {"type": error.code, "message": error.code}}
    assert "tenant-1" not in error.code
    assert "credential-abc" not in error.code


def test_model_proxy_error_emits_sanitized_detail_instead_of_internal_message() -> None:
    error = ProviderFailureError("internal tenant-1 raw-body-leak", detail="个人本月预算总额已用尽")
    response = _error(error)
    body = json.loads(response.body)
    assert body == {
        "type": "error",
        "error": {"type": "model_provider_failure", "message": "个人本月预算总额已用尽"},
    }
    assert "tenant-1" not in json.dumps(body)
    assert "raw-body-leak" not in json.dumps(body)

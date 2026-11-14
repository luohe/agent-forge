from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
from core.agent_sdk.node.model_proxy.contracts import (
    ProviderCredential,
    RuntimeModel,
    RuntimePhysicalIdentity,
    RuntimeRole,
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
        "langgenius/aihubmix/aihubmix",
        "claude-sonnet-4",
        "provider",
        "cred-1",
    )


class _Identity:
    async def resolve(self, _source_ip: str) -> RuntimePhysicalIdentity:
        return _physical()


class _Model:
    async def resolve(self, _identity: RuntimePhysicalIdentity) -> RuntimeModel:
        return _runtime()


class _Credentials:
    async def resolve(self, _runtime: RuntimeModel) -> ProviderCredential:
        return ProviderCredential("secret")


class _Response:
    def __init__(self, *, body: dict | None = None, chunks: list[bytes] | None = None) -> None:
        self.streaming = chunks is not None
        self.content_type = "text/event-stream" if self.streaming else "application/json"
        self._body = body or {}
        self._chunks = chunks or []
        self.closed = False

    async def json_body(self) -> dict:
        return self._body

    async def iter_sse(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def close(self) -> None:
        self.closed = True


class _Adapter:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.calls = 0

    async def messages(self, **_kwargs) -> _Response:
        self.calls += 1
        return self.response


def _app(adapter, *, body_limit=1024, response_limit=1024, event_limit=1024):
    return create_model_proxy_app(
        identity_resolver=_Identity(),
        model_resolver=_Model(),
        credential_repository=_Credentials(),
        adapter=adapter,
        request_body_limit_bytes=body_limit,
        response_limit_bytes=response_limit,
        stream_event_limit_bytes=event_limit,
        stream_timeout_seconds=5,
    )


class _SelfConfigStub:
    """Duck-typed NodeSelfConfig stand-in (logical-binding infra TRD §2 seam)."""

    def __init__(
        self, *, bound: bool = True, service_state: str = "serving", platform_config: dict | None = None
    ) -> None:
        self.physical_node_id = "phys-1"
        self.internal_url = "http://phys:8100"
        self.bound = bound
        self.logical_node_id = "logical-a" if bound else None
        self.service_state = service_state
        self.platform_config = platform_config

    @property
    def effective_node_id(self) -> str:
        return self.logical_node_id if self.bound and self.logical_node_id else self.physical_node_id


def _app_with_self_config(adapter, config, *, body_limit=1024, response_limit=1024, event_limit=1024, stream_timeout=5):
    """Model-proxy app wired the way agent_node.py composes it: static env values
    are fallbacks; a bound holder's platform_config wins at request time."""
    return create_model_proxy_app(
        identity_resolver=_Identity(),
        model_resolver=_Model(),
        credential_repository=_Credentials(),
        adapter=adapter,
        request_body_limit_bytes=body_limit,
        response_limit_bytes=response_limit,
        stream_event_limit_bytes=event_limit,
        stream_timeout_seconds=stream_timeout,
        self_config=config,
    )


def test_request_body_limit_is_independent_of_stream_timeout() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(body={"ok": True}))
        async with TestClient(TestServer(_app(adapter, body_limit=32))) as client:
            response = await client.post("/v1/messages", data=b"{" + b"x" * 64 + b"}")
            assert response.status == 413
            assert adapter.calls == 0

    asyncio.run(run())


def test_nonstream_response_total_limit_closes_upstream() -> None:
    async def run() -> None:
        upstream = _Response(body={"content": "x" * 64})
        async with TestClient(TestServer(_app(_Adapter(upstream), response_limit=32))) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert response.status == 502
            assert upstream.closed

    asyncio.run(run())


def test_single_sse_event_limit_is_not_masked_by_timeout() -> None:
    async def run() -> None:
        upstream = _Response(chunks=[b"data: " + b"x" * 64 + b"\n\n"])
        async with TestClient(TestServer(_app(_Adapter(upstream), event_limit=16, response_limit=1024))) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1, "stream": True})
            assert response.status == 200
            body = await response.read()
            assert b"event: error" in body
            assert b"model_provider_failure" in body
            assert upstream.closed

    asyncio.run(run())


def test_cumulative_stream_limit_is_not_masked_by_timeout() -> None:
    async def run() -> None:
        chunks = [b"data: 1234\n\n", b"data: 5678\n\n"]
        upstream = _Response(chunks=chunks)
        async with TestClient(
            TestServer(_app(_Adapter(upstream), event_limit=32, response_limit=len(chunks[0])))
        ) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1, "stream": True})
            assert response.status == 200
            body = await response.read()
            assert body.startswith(chunks[0])
            assert b"event: error" in body
            assert b"model_provider_failure" in body
            assert upstream.closed

    asyncio.run(run())


def test_cancelled_request_closes_upstream_and_reraises_cancellation(monkeypatch) -> None:
    class BlockingResponse(_Response):
        def __init__(self) -> None:
            super().__init__(chunks=[])
            self.entered = asyncio.Event()

        async def iter_sse(self) -> AsyncIterator[bytes]:
            self.entered.set()
            await asyncio.Event().wait()
            yield b""

    class Response:
        prepared = False

        def __init__(self, **_kwargs) -> None:
            pass

        async def prepare(self, _request) -> None:
            self.prepared = True

        async def write(self, _chunk: bytes) -> None:
            pass

        async def write_eof(self) -> None:
            pass

    async def run() -> None:
        upstream = BlockingResponse()
        app = _app(_Adapter(upstream))
        request = type(
            "Request",
            (),
            {
                "headers": {},
                "transport": type("Transport", (), {"get_extra_info": lambda _self, _name: ("172.22.0.3", 1)})(),
                "content": type(
                    "Content",
                    (),
                    {
                        "iter_chunked": lambda _self, _size: _single_chunk(
                            b'{"messages":[],"max_tokens":1,"stream":true}'
                        )
                    },
                )(),
                "app": app,
            },
        )()
        from core.agent_sdk.node.model_proxy import http_surface

        monkeypatch.setattr(http_surface.web, "StreamResponse", Response)
        task = asyncio.create_task(http_surface._messages(request))
        await upstream.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert upstream.closed

    async def _single_chunk(value: bytes):
        yield value

    import pytest

    asyncio.run(run())


# --- ② 平台级配置从持有器读（agent-node-logical-binding infra TRD §5 / AC-3） ---


def test_platform_config_body_limit_overrides_static_fallback_at_request_time() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(body={"ok": True}))
        config = _SelfConfigStub(platform_config={"model_proxy_body_limit_bytes": 16})
        app = _app_with_self_config(adapter, config, body_limit=1024)  # env fallback stays large
        async with TestClient(TestServer(app)) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert response.status == 413
            assert adapter.calls == 0

    asyncio.run(run())


def test_platform_config_refresh_applies_to_the_next_request_without_rebuild() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(body={"ok": True}))
        config = _SelfConfigStub(platform_config={"model_proxy_body_limit_bytes": 16})
        async with TestClient(TestServer(_app_with_self_config(adapter, config))) as client:
            rejected = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert rejected.status == 413
            # 模拟 config-pull 刷新：同一份 app、同一个进程，仅持有器内容更新。
            config.platform_config = {"model_proxy_body_limit_bytes": 4096}
            accepted = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert accepted.status == 200
            assert adapter.calls == 1

    asyncio.run(run())


def test_platform_config_response_and_event_limits_apply() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(chunks=[b"data: " + b"x" * 32 + b"\n\n"]))
        config = _SelfConfigStub(
            platform_config={
                "model_proxy_event_limit_bytes": 8,
                "model_proxy_response_limit_bytes": 64 * 1024,
            }
        )
        app = _app_with_self_config(adapter, config, event_limit=1024, response_limit=1024)
        async with TestClient(TestServer(app)) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1, "stream": True})
            assert response.status == 200
            body = await response.read()
            assert b"event: error" in body
            assert b"model_provider_failure" in body

    asyncio.run(run())


# --- 下线 fail-closed（infra TRD §6）：未绑定 / offline 等价 instance unavailable ---


def test_unbound_node_fails_model_proxy_closed() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(body={"ok": True}))
        config = _SelfConfigStub(bound=False, service_state=None)
        async with TestClient(TestServer(_app_with_self_config(adapter, config))) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert response.status == 409
            assert (await response.json())["error"]["type"] == "model_runtime_unavailable"
            assert adapter.calls == 0

    asyncio.run(run())


def test_offline_node_fails_closed_and_serving_recovers() -> None:
    async def run() -> None:
        adapter = _Adapter(_Response(body={"ok": True}))
        config = _SelfConfigStub(bound=True, service_state="offline")
        async with TestClient(TestServer(_app_with_self_config(adapter, config))) as client:
            offline = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert offline.status == 409
            assert (await offline.json())["error"]["type"] == "model_runtime_unavailable"
            config.service_state = "serving"
            serving = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1})
            assert serving.status == 200
            assert adapter.calls == 1

    asyncio.run(run())


def test_real_aiohttp_disconnect_closes_upstream() -> None:
    class EndlessStream:
        def __init__(self) -> None:
            self.closed = False

        async def __aiter__(self):
            while True:
                yield {"type": "content_block_delta", "delta": {"text": "x" * 4096}}
                await asyncio.sleep(0)

        async def aclose(self) -> None:
            self.closed = True

    async def run() -> None:
        stream = EndlessStream()

        async def call(**_kwargs):
            return stream

        adapter = LiteLLMMessagesAdapter(call=call)
        async with TestClient(TestServer(_app(adapter, response_limit=64 * 1024 * 1024, event_limit=8192))) as client:
            response = await client.post("/v1/messages", json={"messages": [], "max_tokens": 1, "stream": True})
            assert await response.content.read(1024)
            response.close()
            for _ in range(100):
                if stream.closed:
                    break
                await asyncio.sleep(0.01)
            assert stream.closed

    asyncio.run(run())

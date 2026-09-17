from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from dataclasses import dataclass

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from core.agent_model_gateway.contracts import RuntimeModelIdentity, RuntimeRole, RuntimeTokenClaims, RuntimeType
from core.agent_model_gateway.errors import InvalidRuntimeToken
from core.agent_model_gateway.http_surface import create_gateway_app

IDENTITY = RuntimeModelIdentity(
    tenant_id="tenant-1",
    app_id="app-1",
    agent_id="agent-1",
    runtime_type=RuntimeType.CLAUDE,
    runtime_role=RuntimeRole.PUBLISHED,
    instance_id="instance-1",
    generation=1,
    logical_models=("claude-default",),
    policy_version=1,
    config_source_id="snapshot-1",
    config_fingerprint="fingerprint-1",
)


class _Verifier:
    def verify_access_token(self, token: str) -> RuntimeTokenClaims:
        if token != "valid-runtime-token":
            raise InvalidRuntimeToken("invalid")
        from datetime import UTC, datetime, timedelta

        _RESOLVER_CONTEXT.set("request-context")
        now = datetime.now(UTC)
        return RuntimeTokenClaims(
            identity=IDENTITY, jti="jti-secret", issued_at=now, not_before=now, expires_at=now + timedelta(minutes=5)
        )


class _Resolver:
    def __init__(self, identity: RuntimeModelIdentity = IDENTITY) -> None:
        self.identity = identity
        self.thread_id: int | None = None
        self.context_value: str | None = None

    def resolve(self, _token_identity: RuntimeModelIdentity) -> RuntimeModelIdentity:
        import threading

        self.thread_id = threading.get_ident()
        self.context_value = _RESOLVER_CONTEXT.get(None)
        return self.identity


_RESOLVER_CONTEXT: contextvars.ContextVar[str] = contextvars.ContextVar("resolver_context")


@dataclass
class _UpstreamResponse:
    status: int
    headers: dict[str, str]
    chunks: tuple[bytes, ...]
    closed: bool = False
    stream_error: Exception | None = None
    close_error: Exception | None = None

    async def iter_chunks(self):
        for chunk in self.chunks:
            yield chunk
        if self.stream_error:
            raise self.stream_error

    async def close(self) -> None:
        self.closed = True
        if self.close_error:
            raise self.close_error


class _Guardrail:
    def __init__(self) -> None:
        self.contents: list[str] = []

    async def evaluate(self, *, stage: object, content: str, context: object):
        from core.agent_model_gateway.contracts import ContentSafetyDecision

        self.contents.append(content)
        return ContentSafetyDecision(action="allow", content=content)


class _Upstream:
    def __init__(self, response: _UpstreamResponse | None = None, error: Exception | None = None) -> None:
        self.response = response or _UpstreamResponse(200, {"Content-Type": "application/json"}, (b'{"ok":true}',))
        self.error = error
        self.calls: list[tuple[bytes, dict[str, str]]] = []

    async def post_messages(self, *, body: bytes, headers: dict[str, str]) -> _UpstreamResponse:
        self.calls.append((body, headers))
        if self.error:
            raise self.error
        return self.response

    async def close(self) -> None:
        return None


def _app(
    upstream: _Upstream,
    *,
    resolver: _Resolver | None = None,
    body_limit: int = 1024,
    content_safety: object | None = None,
) -> web.Application:
    return create_gateway_app(
        token_verifier=_Verifier(),
        current_identity_resolver=resolver or _Resolver(),
        upstream=upstream,
        downstream_model_alias="litellm-claude-alias",
        request_body_limit_bytes=body_limit,
        content_safety=content_safety,
    )


async def _client(app: web.Application) -> TestClient:
    client = TestClient(TestServer(app))
    await client.start_server()
    return client


def test_health_and_authentication_fail_closed() -> None:
    async def run() -> None:
        client = await _client(_app(_Upstream()))
        try:
            health = await client.get("/health")
            assert health.status == 200
            response = await client.post("/v1/messages", json={"model": "claude-default"})
            assert response.status == 401
            assert (await response.json())["error"]["type"] == "gateway_token_invalid"
        finally:
            await client.close()

    asyncio.run(run())


def test_sync_resolver_runs_off_event_loop_with_contextvars_preserved() -> None:
    async def run() -> None:
        import threading

        resolver = _Resolver()
        client = await _client(_app(_Upstream(), resolver=resolver))
        try:
            response = await client.post(
                "/v1/messages",
                json={"model": "claude-default"},
                headers={"Authorization": "Bearer valid-runtime-token"},
            )
            assert response.status == 200
            assert resolver.thread_id != threading.get_ident()
            assert resolver.context_value == "request-context"
        finally:
            await client.close()

    asyncio.run(run())


def test_acl_and_stale_current_identity_are_rejected_before_upstream() -> None:
    async def run() -> None:
        upstream = _Upstream()
        client = await _client(_app(upstream))
        stale = await _client(_app(upstream, resolver=_Resolver(IDENTITY.model_copy(update={"generation": 2}))))
        headers = {"Authorization": "Bearer valid-runtime-token"}
        try:
            denied = await client.post("/v1/messages", json={"model": "other"}, headers=headers)
            assert denied.status == 403
            conflict = await stale.post("/v1/messages", json={"model": "claude-default"}, headers=headers)
            assert conflict.status == 409
            assert upstream.calls == []
        finally:
            await client.close()
            await stale.close()

    asyncio.run(run())


def test_body_limit_and_invalid_json_are_rejected() -> None:
    async def run() -> None:
        headers = {"Authorization": "Bearer valid-runtime-token", "Content-Type": "application/json"}
        client = await _client(_app(_Upstream(), body_limit=40))
        try:
            too_large = await client.post(
                "/v1/messages", data=b'{"model":"claude-default","messages":"xxxxxxxx"}', headers=headers
            )
            assert too_large.status == 413
            invalid = await client.post("/v1/messages", data=b"not-json", headers=headers)
            assert invalid.status == 400
        finally:
            await client.close()

    asyncio.run(run())


def test_json_and_sse_are_streamed_as_original_bytes_status_and_content_type() -> None:
    async def run() -> None:
        headers = {"Authorization": "Bearer valid-runtime-token", "Content-Type": "application/json"}
        json_upstream = _Upstream(
            _UpstreamResponse(429, {"Content-Type": "application/json; charset=utf-8"}, (b'{"error":', b'"rate"}'))
        )
        json_client = await _client(_app(json_upstream))
        sse_response = _UpstreamResponse(
            200,
            {"Content-Type": "text/event-stream", "x-request-id": "upstream-1"},
            (b": ping\n\n", b"event: message\ndata: {}\n\n"),
        )
        sse_upstream = _Upstream(sse_response)
        sse_client = await _client(_app(sse_upstream))
        try:
            response = await json_client.post(
                "/v1/messages", data=json.dumps({"model": "claude-default"}), headers=headers
            )
            assert response.status == 429
            assert await response.read() == b'{"error":"rate"}'
            forwarded_payload = json.loads(json_upstream.calls[0][0])
            assert forwarded_payload["model"] == "litellm-claude-alias"
            stream = await sse_client.post(
                "/v1/messages",
                data=json.dumps({"model": "claude-default", "stream": True, "metadata": {"keep": [1, 2]}}),
                headers={**headers, "X-Request-ID": "client-controlled"},
            )
            sse_payload = json.loads(sse_upstream.calls[0][0])
            assert sse_payload == {"model": "litellm-claude-alias", "stream": True, "metadata": {"keep": [1, 2]}}
            forwarded_headers = sse_upstream.calls[0][1]
            assert forwarded_headers["X-Request-ID"] != "client-controlled"
            assert stream.headers["X-Request-ID"] == forwarded_headers["X-Request-ID"]
            assert stream.headers.getall("X-Request-ID") == [forwarded_headers["X-Request-ID"]]
            assert stream.headers["Content-Type"] == "text/event-stream"
            assert await stream.read() == b": ping\n\nevent: message\ndata: {}\n\n"
            assert sse_response.closed is True
        finally:
            await json_client.close()
            await sse_client.close()

    asyncio.run(run())


def test_input_guardrail_hook_receives_request_without_parsing_stream_output() -> None:
    async def run() -> None:
        guardrail = _Guardrail()
        client = await _client(_app(_Upstream(), content_safety=guardrail))
        body = '{"model":"claude-default","messages":[{"content":"hello"}]}'
        try:
            response = await client.post(
                "/v1/messages",
                data=body,
                headers={"Authorization": "Bearer valid-runtime-token", "Content-Type": "application/json"},
            )
            assert response.status == 200
            assert guardrail.contents == [body]
        finally:
            await client.close()

    asyncio.run(run())


def test_stream_failure_after_headers_logs_interruption_and_close_failure(caplog: pytest.LogCaptureFixture) -> None:
    async def run() -> None:
        upstream_response = _UpstreamResponse(
            200,
            {"Content-Type": "text/event-stream"},
            (b"event: message\ndata: partial\n\n",),
            stream_error=aiohttp.ClientPayloadError("stream-secret"),
            close_error=RuntimeError("close-secret"),
        )
        client = await _client(_app(_Upstream(upstream_response)))
        try:
            with caplog.at_level(logging.WARNING):
                response = await client.post(
                    "/v1/messages",
                    json={"model": "claude-default", "stream": True},
                    headers={"Authorization": "Bearer valid-runtime-token"},
                )
                assert response.status == 200
                with pytest.raises(aiohttp.ClientPayloadError):
                    await response.read()
            assert upstream_response.closed is True
            gateway_records = [
                record for record in caplog.records if record.name == "core.agent_model_gateway.http_surface"
            ]
            gateway_logs = "\n".join(record.getMessage() for record in gateway_records)
            assert "stream_interrupted" in gateway_logs
            assert "upstream close failed" in gateway_logs
            assert "stream-secret" not in gateway_logs
            assert "close-secret" not in gateway_logs
        finally:
            await client.close()

    asyncio.run(run())


def test_upstream_failure_is_sanitized_in_response_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    async def run() -> None:
        secret = "litellm-super-secret"
        client = await _client(_app(_Upstream(error=aiohttp.ClientConnectionError(secret))))
        try:
            with caplog.at_level(logging.WARNING):
                response = await client.post(
                    "/v1/messages",
                    json={"model": "claude-default", "messages": [{"content": "private-body"}]},
                    headers={"Authorization": "Bearer valid-runtime-token"},
                )
            assert response.status == 502
            assert (await response.json())["error"]["type"] == "provider_unavailable"
            logs = caplog.text
            assert secret not in logs
            assert "private-body" not in logs
            assert "valid-runtime-token" not in logs
        finally:
            await client.close()

    asyncio.run(run())

"""Runtime-facing HTTP surface bound only to the dedicated Docker bridge."""

from __future__ import annotations

import asyncio
import json
import logging

from aiohttp import web

from .contracts import CredentialRepository, ModelAdapter, RuntimeIdentityResolver, RuntimeModelResolver
from .errors import ModelProxyError, ProviderFailureError

_IDENTITY = web.AppKey("model_proxy_identity", RuntimeIdentityResolver)
_MODEL = web.AppKey("model_proxy_model", RuntimeModelResolver)
_CREDENTIALS = web.AppKey("model_proxy_credentials", CredentialRepository)
_ADAPTER = web.AppKey("model_proxy_adapter", ModelAdapter)
_BODY_LIMIT = web.AppKey("model_proxy_body_limit", int)
_STREAM_TIMEOUT = web.AppKey("model_proxy_stream_timeout", float)
_RESPONSE_LIMIT = web.AppKey("model_proxy_response_limit", int)
_EVENT_LIMIT = web.AppKey("model_proxy_event_limit", int)
logger = logging.getLogger(__name__)


def _error(code: str, status: int) -> web.Response:
    return web.json_response({"type": "error", "error": {"type": code, "message": code}}, status=status)


async def _read_bounded(request: web.Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.content.iter_chunked(min(64 * 1024, limit + 1)):
        body.extend(chunk)
        if len(body) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(body))
    return bytes(body)


async def _messages(request: web.Request) -> web.StreamResponse:
    if any(name.lower() in {"forwarded", "x-forwarded-for", "x-real-ip"} for name in request.headers):
        return _error("untrusted_identity_header", 400)
    peer = request.transport.get_extra_info("peername") if request.transport else None
    if not peer or not isinstance(peer[0], str):
        return _error("runtime_identity_unavailable", 401)
    try:
        raw = await _read_bounded(request, request.app[_BODY_LIMIT])
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("request must be an object")
        physical = await request.app[_IDENTITY].resolve(peer[0])
        runtime = await request.app[_MODEL].resolve(physical)
        credential = await request.app[_CREDENTIALS].resolve(runtime)
        upstream = await request.app[_ADAPTER].messages(runtime=runtime, credential=credential, payload=payload)
    except (ValueError, json.JSONDecodeError):
        return _error("invalid_request", 400)
    except ModelProxyError as error:
        return _error(error.code, error.status)

    response: web.StreamResponse | None = None
    try:
        if not upstream.streaming:
            body = await upstream.json_body()
            encoded = json.dumps(body, separators=(",", ":")).encode()
            if len(encoded) > request.app[_RESPONSE_LIMIT]:
                raise ProviderFailureError("model response exceeds configured limit")
            return web.Response(body=encoded, content_type="application/json")
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache"})
        await response.prepare(request)
        total = 0
        iterator = upstream.iter_sse().__aiter__()
        while True:
            try:
                chunk = await asyncio.wait_for(iterator.__anext__(), timeout=request.app[_STREAM_TIMEOUT])
            except StopAsyncIteration:
                break
            if len(chunk) > request.app[_EVENT_LIMIT]:
                raise ProviderFailureError("model stream event exceeds configured limit")
            total += len(chunk)
            if total > request.app[_RESPONSE_LIMIT]:
                raise ProviderFailureError("model stream exceeds configured limit")
            await response.write(chunk)
        await response.write_eof()
        return response
    except asyncio.CancelledError:
        raise
    except (TimeoutError, ConnectionError):
        if response is not None and response.prepared:
            logger.info("Node model proxy stream closed after timeout or disconnect")
            return response
        raise
    except Exception as error:
        logger.warning("Node model proxy stream interrupted", exc_info=True)
        if response is not None and response.prepared:
            return response
        if isinstance(error, ModelProxyError):
            return _error(error.code, error.status)
        return _error(ProviderFailureError.code, ProviderFailureError.status)
    finally:
        await upstream.close()


def create_model_proxy_app(
    *,
    identity_resolver: RuntimeIdentityResolver,
    model_resolver: RuntimeModelResolver,
    credential_repository: CredentialRepository,
    adapter: ModelAdapter,
    request_body_limit_bytes: int,
    stream_timeout_seconds: float = 1200,
    response_limit_bytes: int = 32 * 1024 * 1024,
    stream_event_limit_bytes: int = 1024 * 1024,
) -> web.Application:
    app = web.Application(client_max_size=request_body_limit_bytes)
    app[_IDENTITY] = identity_resolver
    app[_MODEL] = model_resolver
    app[_CREDENTIALS] = credential_repository
    app[_ADAPTER] = adapter
    app[_BODY_LIMIT] = request_body_limit_bytes
    app[_STREAM_TIMEOUT] = stream_timeout_seconds
    app[_RESPONSE_LIMIT] = response_limit_bytes
    app[_EVENT_LIMIT] = stream_event_limit_bytes
    app.router.add_post("/v1/messages", _messages)
    return app

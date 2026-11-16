"""Aiohttp transport adapter for the dedicated model-proxy Docker bridge."""

from __future__ import annotations

import asyncio
import json
import logging

from aiohttp import web
from pydantic import ValidationError

from .contracts import (
    CredentialRepository,
    ModelAdapter,
    RuntimeIdentityResolver,
    RuntimeModelResolver,
)
from .errors import (
    IdentityResolutionError,
    InvalidModelRequestError,
    ModelProxyError,
    ModelRequestTooLargeError,
    ProviderFailureError,
    ProviderTimeoutError,
)
from .request_models import MessagesRequest
from .use_case import SendModelMessage

_USE_CASE = web.AppKey("model_proxy_use_case", SendModelMessage)
_BODY_LIMIT = web.AppKey("model_proxy_body_limit", int)
_STREAM_TIMEOUT = web.AppKey("model_proxy_stream_timeout", float)
_RESPONSE_LIMIT = web.AppKey("model_proxy_response_limit", int)
_EVENT_LIMIT = web.AppKey("model_proxy_event_limit", int)
logger = logging.getLogger(__name__)


def _error(error: ModelProxyError) -> web.Response:
    # `message` carries the sanitized upstream reason when one was produced;
    # otherwise it falls back to the stable machine code. It never echoes the
    # internal exception text (which may hold tenant ids, credentials, URLs or
    # raw bodies).
    return web.json_response(
        {"type": "error", "error": {"type": error.code, "message": error.detail or error.code}},
        status=error.status,
    )


async def _read_bounded(request: web.Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.content.iter_chunked(min(64 * 1024, limit + 1)):
        body.extend(chunk)
        if len(body) > limit:
            raise ModelRequestTooLargeError("model request exceeds configured limit")
    return bytes(body)


def _forward_protocol_headers(request: web.Request, payload: dict) -> None:
    """Keep Claude Code's beta selection. Other client headers stay off the upstream call."""
    beta = request.headers.get("anthropic-beta")
    if beta is None:
        return
    if not beta.strip() or any(char in beta for char in "\r\n") or len(beta) > 1024:
        raise InvalidModelRequestError("invalid anthropic-beta header")
    payload["extra_headers"] = {"anthropic-beta": beta.strip()}


async def _messages(request: web.Request) -> web.StreamResponse:
    header_names = [name.lower() for name in request.headers]
    if any(name in {"forwarded", "x-forwarded-for", "x-real-ip"} for name in header_names):
        return _error(InvalidModelRequestError("untrusted identity header"))
    peer = request.transport.get_extra_info("peername") if request.transport else None
    if not peer or not isinstance(peer[0], str):
        return _error(IdentityResolutionError("runtime identity unavailable"))
    try:
        raw = await _read_bounded(request, request.app[_BODY_LIMIT])
        parsed = json.loads(raw)
        validated = MessagesRequest.model_validate(parsed)
        payload = validated.passthrough_payload()
        _forward_protocol_headers(request, payload)
        upstream = await request.app[_USE_CASE].execute(source_ip=peer[0], payload=payload)
    except (json.JSONDecodeError, ValidationError, TypeError):
        return _error(InvalidModelRequestError("invalid Messages request"))
    except ModelProxyError as error:
        logger.warning("model proxy rejected request: code=%s detail=%s", error.code, str(error))
        return _error(error)
    except web.HTTPException:
        raise
    except Exception:
        logger.exception("Unexpected model proxy request failure")
        return _error(ProviderFailureError("model proxy infrastructure failed"))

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
    except (ConnectionResetError, BrokenPipeError):
        logger.info("Node model proxy client disconnected")
        return response if response is not None else web.Response(status=499)
    except Exception as error:
        logger.warning("Node model proxy stream interrupted", exc_info=True)
        proxy_error = error if isinstance(error, ModelProxyError) else ProviderFailureError(str(error))
        if isinstance(error, TimeoutError):
            proxy_error = ProviderTimeoutError("model provider stream timed out")
        if response is not None and response.prepared:
            payload = {"type": "error", "error": {"type": proxy_error.code, "message": proxy_error.detail or proxy_error.code}}
            try:
                encoded = json.dumps(payload, separators=(",", ":")).encode()
                await response.write(b"event: error\ndata: " + encoded + b"\n\n")
                await response.write_eof()
            except (ConnectionResetError, BrokenPipeError):
                pass
            return response
        return _error(proxy_error)
    finally:
        try:
            await upstream.close()
        except ModelProxyError:
            logger.warning("Node model proxy upstream cleanup failed", exc_info=True)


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
    # aiohttp's own cap never runs: this handler reads the body itself.
    app = web.Application(client_max_size=0)
    app[_USE_CASE] = SendModelMessage(
        identity_resolver=identity_resolver,
        model_resolver=model_resolver,
        credential_repository=credential_repository,
        adapter=adapter,
    )
    app[_BODY_LIMIT] = request_body_limit_bytes
    app[_STREAM_TIMEOUT] = stream_timeout_seconds
    app[_RESPONSE_LIMIT] = response_limit_bytes
    app[_EVENT_LIMIT] = stream_event_limit_bytes
    app.router.add_post("/v1/messages", _messages)
    return app

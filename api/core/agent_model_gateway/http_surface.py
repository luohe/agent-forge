"""Claude-only aiohttp transport for Agent Model Gateway."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Protocol, cast
from uuid import uuid4

import aiohttp
from aiohttp import web

from core.agent_model_gateway.authorization import authorize_model_request
from core.agent_model_gateway.contracts import ContentSafetyStage, RuntimeModelIdentity
from core.agent_model_gateway.errors import InvalidRuntimeToken, ModelNotAllowed, RuntimeIdentityStale
from core.agent_model_gateway.guardrails import AllowAllContentSafety
from core.agent_model_gateway.ports import ContentSafetyPort, RuntimeTokenVerifier

logger = logging.getLogger(__name__)

_VERIFIER = web.AppKey("token_verifier", object)
_RESOLVER = web.AppKey("current_identity_resolver", object)
_UPSTREAM = web.AppKey("upstream", object)
_BODY_LIMIT = web.AppKey("request_body_limit", int)
_BODY_TIMEOUT = web.AppKey("request_body_timeout", float)
_DOWNSTREAM_MODEL_ALIAS = web.AppKey("downstream_model_alias", str)
_GUARDRAIL = web.AppKey("content_safety", object)
_REQUEST_ID_HEADERS = frozenset({"x-request-id", "request-id"})


class CurrentIdentityResolver(Protocol):
    def resolve(self, token_identity: RuntimeModelIdentity) -> RuntimeModelIdentity: ...


class UpstreamResponse(Protocol):
    status: int
    headers: dict[str, str]

    def iter_chunks(self) -> Any: ...
    async def close(self) -> None: ...


class MessagesUpstream(Protocol):
    async def post_messages(self, *, body: bytes, headers: dict[str, str]) -> UpstreamResponse: ...
    async def close(self) -> None: ...


def _error(error_type: str, message: str, status: int, request_id: str) -> web.Response:
    return web.json_response(
        {"error": {"type": error_type, "message": message, "request_id": request_id}},
        status=status,
        headers={"X-Request-ID": request_id},
    )


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _read_bounded_body(request: web.Request, limit: int) -> bytes:
    if request.content_length is not None and request.content_length > limit:
        raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=request.content_length)
    body = bytearray()
    async for chunk in request.content.iter_chunked(min(limit + 1, 64 * 1024)):
        body.extend(chunk)
        if len(body) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(body))
    return bytes(body)


def _rewrite_model(payload: dict[str, Any], alias: str) -> bytes:
    rewritten = {**payload, "model": alias}
    return json.dumps(rewritten, ensure_ascii=False, separators=(",", ":")).encode()


def _server_request_headers(headers: Any, request_id: str) -> dict[str, str]:
    forwarded = {name: value for name, value in headers.items() if name.lower() not in _REQUEST_ID_HEADERS}
    forwarded["X-Request-ID"] = request_id
    return forwarded


async def _close_upstream(upstream: UpstreamResponse, request_id: str) -> None:
    try:
        await upstream.close()
    except Exception as error:
        logger.warning(
            "Agent Model Gateway upstream close failed",
            extra={"request_id": request_id, "error_type": type(error).__name__},
        )


async def _messages(request: web.Request) -> web.StreamResponse:
    request_id = str(uuid4())
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer ") or not authorization[7:].strip():
        return _error("gateway_token_invalid", "The runtime token is invalid.", 401, request_id)
    verifier = cast(RuntimeTokenVerifier, request.app[_VERIFIER])
    resolver = cast(CurrentIdentityResolver, request.app[_RESOLVER])
    content_safety = cast(ContentSafetyPort, request.app[_GUARDRAIL])
    upstream_client = cast(MessagesUpstream, request.app[_UPSTREAM])
    try:
        claims = verifier.verify_access_token(authorization[7:].strip())
    except InvalidRuntimeToken:
        return _error("gateway_token_invalid", "The runtime token is invalid.", 401, request_id)

    try:
        body = await asyncio.wait_for(
            _read_bounded_body(request, request.app[_BODY_LIMIT]),
            timeout=request.app[_BODY_TIMEOUT],
        )
    except web.HTTPRequestEntityTooLarge:
        return _error("request_too_large", "The request body exceeds the configured limit.", 413, request_id)
    except TimeoutError:
        return _error("request_timeout", "The request body timed out.", 408, request_id)
    try:
        payload = json.loads(body)
        requested_model = payload.get("model") if isinstance(payload, dict) else None
        if not isinstance(requested_model, str):
            raise ValueError
    except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
        return _error("invalid_request", "The request body must be a JSON object with a model.", 400, request_id)

    try:
        current_identity = await asyncio.to_thread(resolver.resolve, claims.identity)
        model_authorization = authorize_model_request(
            token_identity=claims.identity,
            current_identity=current_identity,
            requested_model=requested_model,
            token_jti=claims.jti,
        )
    except ModelNotAllowed:
        return _error("model_not_allowed", "The runtime is not allowed to use the requested model.", 403, request_id)
    except RuntimeIdentityStale:
        return _error("runtime_identity_stale", "The runtime identity is stale.", 409, request_id)

    decision = await content_safety.evaluate(
        stage=ContentSafetyStage.INPUT,
        content=body.decode("utf-8"),
        context={"audit_context": model_authorization.audit_context.model_dump(mode="json")},
    )
    if decision.action != "allow":
        return _error("content_blocked", "The request was blocked by content policy.", 403, request_id)

    downstream_body = _rewrite_model(payload, request.app[_DOWNSTREAM_MODEL_ALIAS])
    try:
        upstream = await upstream_client.post_messages(
            body=downstream_body,
            headers=_server_request_headers(request.headers, request_id),
        )
    except (TimeoutError, aiohttp.ClientError):
        logger.warning("Agent Model Gateway upstream request failed", extra={"request_id": request_id})
        return _error("provider_unavailable", "The model provider is unavailable.", 502, request_id)

    response_headers = {
        name: value for name, value in upstream.headers.items() if name.lower() not in _REQUEST_ID_HEADERS
    }
    response_headers["X-Request-ID"] = request_id
    response = web.StreamResponse(status=upstream.status, headers=response_headers)
    prepared = False
    try:
        await response.prepare(request)
        prepared = True
        async for chunk in upstream.iter_chunks():
            await response.write(chunk)
        await response.write_eof()
    except (aiohttp.ClientError, TimeoutError) as error:
        if not prepared:
            return _error("provider_unavailable", "The model provider is unavailable.", 502, request_id)
        logger.warning(
            "Agent Model Gateway stream_interrupted",
            extra={"request_id": request_id, "event": "stream_interrupted", "error_type": type(error).__name__},
        )
        raise
    except (ConnectionResetError, asyncio.CancelledError):
        raise
    finally:
        await _close_upstream(upstream, request_id)
    return response


async def _cleanup(app: web.Application) -> None:
    await cast(MessagesUpstream, app[_UPSTREAM]).close()


def create_gateway_app(
    *,
    token_verifier: RuntimeTokenVerifier,
    current_identity_resolver: CurrentIdentityResolver,
    upstream: MessagesUpstream,
    downstream_model_alias: str,
    request_body_limit_bytes: int,
    request_body_timeout_seconds: float = 30.0,
    content_safety: Any | None = None,
) -> web.Application:
    """Build the isolated Claude Messages gateway application."""
    if request_body_limit_bytes < 1 or request_body_timeout_seconds <= 0 or not downstream_model_alias.strip():
        raise ValueError("request limits and downstream model alias must be valid")
    app = web.Application(client_max_size=request_body_limit_bytes)
    app[_VERIFIER] = token_verifier
    app[_RESOLVER] = current_identity_resolver
    app[_UPSTREAM] = upstream
    app[_BODY_LIMIT] = request_body_limit_bytes
    app[_BODY_TIMEOUT] = request_body_timeout_seconds
    app[_DOWNSTREAM_MODEL_ALIAS] = downstream_model_alias
    app[_GUARDRAIL] = content_safety or AllowAllContentSafety()
    app.router.add_get("/health", _health)
    app.router.add_post("/v1/messages", _messages)
    app.on_cleanup.append(_cleanup)
    return app

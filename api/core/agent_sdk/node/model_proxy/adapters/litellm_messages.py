"""LiteLLM adapter preserving the Anthropic Messages-compatible HTTP contract."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol, override

from core.agent_sdk.node.model_proxy.contracts import ModelResponse, ProviderCredential, RuntimeModel
from core.agent_sdk.node.model_proxy.errors import (
    ModelProxyError,
    ProviderAuthenticationError,
    ProviderFailureError,
    ProviderOverloadedError,
    ProviderPermissionError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    UnsafeEndpointError,
)


def _apply_credential_extra_headers(kwargs: dict[str, Any], credential: ProviderCredential) -> None:
    """Merge per-config extra headers (e.g. gateway auth codes) into the request.

    Request-level headers merge first; credential headers win on key collision —
    they belong to the resolved credential, not to the caller's payload.
    """
    if not credential.extra_headers:
        return
    headers = dict(kwargs.get("extra_headers") or {})
    headers.update(credential.extra_headers)
    kwargs["extra_headers"] = headers


def _extract_upstream_detail(error: Exception) -> str | None:
    """Best-effort, bounded, sanitized extraction of the upstream gateway's reason.

    Non-standard gateways (e.g. llm-gw) collapse into a generic
    ``litellm.APIError`` whose message is ``"<chain> - <upstream reason>"``. Pull the
    trailing reason, collapse whitespace, and bound it so an oversized or echoing
    upstream body can never flood (or leak) through the error boundary. The internal
    ``message`` (Exception.args) is deliberately NOT used here — it may carry tenant
    ids, credentials or raw bodies.
    """
    raw = getattr(error, "message", None) or str(error)
    if not raw:
        return None
    text = str(raw)
    if " - " in text:
        text = text.rsplit(" - ", 1)[1]
    text = " ".join(text.split())
    text = text.strip(" '\"`")
    if not text:
        return None
    return text[:160]


def _map_provider_error(error: Exception) -> ModelProxyError:
    if isinstance(error, TimeoutError):
        return ProviderTimeoutError("model provider request timed out")
    try:
        import litellm
    except ImportError:
        return ProviderFailureError("model provider request failed")

    detail = _extract_upstream_detail(error)

    # Classify by the upstream HTTP status first. It is the most reliable signal
    # and survives non-standard error bodies that litellm cannot map onto its
    # typed exceptions — a plain 403 like llm-gw's "预算已用尽" otherwise falls
    # through to a generic 502 and loses both the status and the reason.
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        for code, proxy_type in (
            (400, ProviderRequestError),
            (401, ProviderAuthenticationError),
            (403, ProviderPermissionError),
            (408, ProviderTimeoutError),
            (429, ProviderRateLimitError),
            (503, ProviderOverloadedError),
            (529, ProviderOverloadedError),
        ):
            if status == code:
                return proxy_type("model provider request failed", detail=detail)

    # The status block above already classifies every openai typed error that
    # carries a status_code (400/401/403/408/429/503/529). litellm.Timeout is the
    # one that has none — and it is not a builtin TimeoutError, so the check at
    # the top misses it too. Handle it here, then fall through.
    if isinstance(error, litellm.Timeout):
        return ProviderTimeoutError("model provider request failed", detail=detail)

    return ProviderFailureError("model provider request failed", detail=detail)


class LiteLLMHTTPHandler(Protocol):
    @property
    def proxy_configured(self) -> bool: ...

    async def close(self) -> None: ...


class _LiteLLMResponse(ModelResponse):
    def __init__(self, value: Any, *, streaming: bool) -> None:
        self._value = value
        self.streaming = streaming
        self.content_type = "text/event-stream" if streaming else "application/json"
        self._closed = False

    @override
    async def json_body(self) -> dict[str, Any]:
        if self.streaming:
            raise ProviderFailureError("streaming response has no JSON body")
        value = self._value.model_dump(mode="json") if hasattr(self._value, "model_dump") else self._value
        if not isinstance(value, dict):
            raise ProviderFailureError("LiteLLM returned an invalid Messages response")
        return value

    @override
    async def iter_sse(self) -> AsyncIterator[bytes]:
        if not self.streaming:
            raise ProviderFailureError("non-streaming response has no SSE body")
        try:
            async for event in self._value:
                if isinstance(event, bytes):
                    if event.startswith((b"data:", b"event:")):
                        yield event if event.endswith(b"\n\n") else event.rstrip(b"\n") + b"\n\n"
                    else:
                        yield b"data: " + event + b"\n\n"
                else:
                    value = event.model_dump(mode="json") if hasattr(event, "model_dump") else event
                    yield b"data: " + json.dumps(value, separators=(",", ":")).encode() + b"\n\n"
        except asyncio.CancelledError:
            raise
        except Exception as error:
            raise ProviderFailureError("model provider stream failed") from error
        finally:
            await self.close()

    @override
    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close = getattr(self._value, "aclose", None)
        if close is not None:
            try:
                await close()
            except Exception as error:
                raise ProviderFailureError("model provider response cleanup failed") from error


class LiteLLMMessagesAdapter:
    """Call LiteLLM's Anthropic Messages entry and forward the provider stream."""

    def __init__(
        self,
        *,
        first_response_timeout_seconds: float | Callable[[], float] = 30.0,
        call: Callable[..., Awaitable[Any]] | None = None,
        http_handler: LiteLLMHTTPHandler | None = None,
    ) -> None:
        # ``first_response_timeout_seconds`` also accepts a provider callable
        # (agent-node-logical-binding AC-3): it is resolved per request so a
        # config-pull refresh of the platform config applies without rebuilding
        # the adapter.
        self._first_response_timeout_seconds = first_response_timeout_seconds
        self._call = call
        self._http_handler = http_handler

    def _first_response_timeout(self) -> float:
        timeout = self._first_response_timeout_seconds
        return timeout() if callable(timeout) else timeout

    def _bind_outbound_client(self, kwargs: dict[str, Any], *, provider: str) -> None:
        """Give LiteLLM the SSRF client in the shape each provider accepts.

        ``anthropic`` and ``gemini`` take ``client`` as a LiteLLM HTTP handler.
        ``openai`` is the Chat Completions protocol, not api.openai.com. LiteLLM
        sends that protocol with the OpenAI SDK, whose ``client`` argument is an
        SDK client, so the proxy httpx session goes through ``aclient_session``.
        """
        if self._http_handler is None:
            return
        if provider != "openai":
            kwargs["client"] = self._http_handler
            return
        session = getattr(self._http_handler, "client", None)
        if session is None:
            return
        import litellm

        litellm.aclient_session = session

    async def messages(
        self, *, runtime: RuntimeModel, credential: ProviderCredential, payload: dict[str, Any]
    ) -> ModelResponse:
        kwargs = {key: value for key, value in payload.items() if key != "model"}
        if credential.api_base is not None and (self._http_handler is None or not self._http_handler.proxy_configured):
            raise UnsafeEndpointError("custom model endpoint requires the Dify SSRF proxy")
        kwargs.update(
            model=runtime.model,
            custom_llm_provider=credential.litellm_provider,
            api_base=credential.api_base,
        )
        if credential.api_key is not None:
            kwargs["api_key"] = credential.api_key
        kwargs["drop_params"] = True
        kwargs["num_retries"] = 0
        self._bind_outbound_client(kwargs, provider=credential.litellm_provider)
        _apply_credential_extra_headers(kwargs, credential)
        call = self._call
        if call is None:
            import litellm

            litellm.suppress_debug_info = True
            litellm.redact_messages_in_exceptions = True
            # OpenAI-compatible gateways behind Aihubmix speak Chat Completions.
            # LiteLLM otherwise sends provider "openai" to the Responses API.
            litellm.use_chat_completions_url_for_anthropic_messages = True
            call = litellm.anthropic_messages
        try:
            value = await asyncio.wait_for(call(**kwargs), timeout=self._first_response_timeout())
        except asyncio.CancelledError:
            raise
        except Exception as error:
            raise _map_provider_error(error) from error
        return _LiteLLMResponse(value, streaming=bool(kwargs.get("stream")))

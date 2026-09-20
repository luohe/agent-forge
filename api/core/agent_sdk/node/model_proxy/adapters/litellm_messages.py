"""LiteLLM adapter preserving the Anthropic Messages-compatible HTTP contract."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any, Protocol, override

from core.agent_sdk.node.model_proxy.contracts import ModelResponse, ProviderCredential, ProviderRoute, RuntimeModel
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


def _map_provider_error(error: Exception) -> ModelProxyError:
    if isinstance(error, TimeoutError):
        return ProviderTimeoutError("model provider request timed out")
    try:
        import litellm
    except ImportError:
        return ProviderFailureError("model provider request failed")
    mappings = (
        (litellm.BadRequestError, ProviderRequestError),
        (litellm.AuthenticationError, ProviderAuthenticationError),
        (litellm.PermissionDeniedError, ProviderPermissionError),
        (litellm.RateLimitError, ProviderRateLimitError),
        (litellm.Timeout, ProviderTimeoutError),
        (litellm.ServiceUnavailableError, ProviderOverloadedError),
    )
    for upstream_type, proxy_type in mappings:
        if isinstance(error, upstream_type):
            return proxy_type("model provider request failed")
    status = getattr(error, "status_code", None)
    if status == 529:
        return ProviderOverloadedError("model provider is overloaded")
    return ProviderFailureError("model provider request failed")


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
    """Route only trusted model/provider/credential values and hold concurrency for stream lifetime."""

    def __init__(
        self,
        *,
        max_concurrency: int = 32,
        max_identity_concurrency: int = 4,
        first_response_timeout_seconds: float = 30.0,
        call: Callable[..., Awaitable[Any]] | None = None,
        chat_call: Callable[..., Awaitable[Any]] | None = None,
        responses_call: Callable[..., Awaitable[Any]] | None = None,
        http_handler: LiteLLMHTTPHandler | None = None,
    ) -> None:
        self._global = asyncio.Semaphore(max_concurrency)
        self._identity_limit = max_identity_concurrency
        self._identities: dict[tuple[str, str, str, int], asyncio.Semaphore] = {}
        self._identity_users: dict[tuple[str, str, str, int], int] = {}
        self._identities_lock = asyncio.Lock()
        self._first_response_timeout_seconds = first_response_timeout_seconds
        self._call = call
        self._chat_call = chat_call
        self._responses_call = responses_call
        self._http_handler = http_handler

    async def _retain_identity(self, key: tuple[str, str, str, int]) -> asyncio.Semaphore:
        async with self._identities_lock:
            semaphore = self._identities.setdefault(key, asyncio.Semaphore(self._identity_limit))
            self._identity_users[key] = self._identity_users.get(key, 0) + 1
            return semaphore

    async def _release_identity(self, key: tuple[str, str, str, int]) -> None:
        async with self._identities_lock:
            remaining = self._identity_users.get(key, 1) - 1
            if remaining <= 0:
                self._identity_users.pop(key, None)
                self._identities.pop(key, None)
            else:
                self._identity_users[key] = remaining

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
            **credential.provider_options,
        )
        if credential.api_key is not None:
            kwargs["api_key"] = credential.api_key
        if self._http_handler is not None:
            kwargs["client"] = self._http_handler
        identity_key = (runtime.tenant_id, runtime.instance_id, runtime.runtime_role.value, runtime.generation)
        identity_sem = await self._retain_identity(identity_key)
        stack = AsyncExitStack()
        stack.push_async_callback(self._release_identity, identity_key)
        try:
            await stack.enter_async_context(self._global)
            await stack.enter_async_context(identity_sem)
            call = self._call
            if call is None:
                import litellm

                litellm.suppress_debug_info = True
                litellm.telemetry = False
                if credential.route is ProviderRoute.CHAT_COMPLETIONS:
                    if self._chat_call is not None:
                        call = self._chat_call
                    else:
                        from litellm.llms.anthropic.experimental_pass_through.adapters.handler import (
                            LiteLLMMessagesToCompletionTransformationHandler,
                        )

                        call = LiteLLMMessagesToCompletionTransformationHandler.async_anthropic_messages_handler
                elif credential.route is ProviderRoute.RESPONSES:
                    if self._responses_call is not None:
                        call = self._responses_call
                    else:
                        from litellm.llms.anthropic.experimental_pass_through.responses_adapters.handler import (
                            LiteLLMMessagesToResponsesAPIHandler,
                        )

                        call = LiteLLMMessagesToResponsesAPIHandler.async_anthropic_messages_handler
                else:
                    call = litellm.anthropic_messages
            value = await asyncio.wait_for(call(**kwargs), timeout=self._first_response_timeout_seconds)
        except asyncio.CancelledError:
            await stack.aclose()
            raise
        except Exception as error:
            await stack.aclose()
            raise _map_provider_error(error) from error
        response = _LiteLLMResponse(value, streaming=bool(kwargs.get("stream")))
        original_close = response.close

        async def close_with_limits() -> None:
            try:
                await original_close()
            finally:
                await stack.aclose()

        response.close = close_with_limits  # type: ignore[method-assign]
        return response


LiteLLMAnthropicAdapter = LiteLLMMessagesAdapter

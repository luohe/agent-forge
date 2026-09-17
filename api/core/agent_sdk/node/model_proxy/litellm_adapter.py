"""Explicit official-Anthropic adapter backed by the LiteLLM Python SDK."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from typing import Any, override

from .contracts import AnthropicCredential, ModelResponse, RuntimeModel
from .credentials import _ANTHROPIC_PROVIDER_ALIASES
from .errors import ProviderFailureError, ProviderTimeoutError, ProviderUnsupportedError

_ALLOWED_FIELDS = frozenset(
    {
        "max_tokens",
        "messages",
        "metadata",
        "stop_sequences",
        "stream",
        "system",
        "temperature",
        "thinking",
        "tool_choice",
        "tools",
        "top_k",
        "top_p",
    }
)


class _LiteLLMResponse(ModelResponse):
    def __init__(self, value: Any, *, streaming: bool) -> None:
        self._value = value
        self.streaming = streaming
        self.content_type = "text/event-stream" if streaming else "application/json"
        self._closed = False

    @override
    async def json_body(self) -> dict[str, Any]:
        if self.streaming:
            raise RuntimeError("streaming response has no JSON body")
        value = self._value
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        if not isinstance(value, dict):
            raise ProviderFailureError("LiteLLM returned an invalid Anthropic response")
        return value

    @override
    async def iter_sse(self) -> AsyncIterator[bytes]:
        if not self.streaming:
            raise RuntimeError("non-streaming response has no SSE body")
        try:
            async for event in self._value:
                if isinstance(event, bytes):
                    if event.startswith((b"data:", b"event:")):
                        yield event if event.endswith(b"\n\n") else event.rstrip(b"\n") + b"\n\n"
                    else:
                        yield b"data: " + event + b"\n\n"
                else:
                    if hasattr(event, "model_dump"):
                        event = event.model_dump(mode="json")
                    yield b"data: " + json.dumps(event, separators=(",", ":")).encode() + b"\n\n"
        finally:
            await self.close()

    @override
    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close = getattr(self._value, "aclose", None)
        if close is not None:
            await close()


class LiteLLMAnthropicAdapter:
    """Override every trusted route and hold limits for the complete stream lifetime."""

    def __init__(
        self,
        *,
        max_concurrency: int = 32,
        max_identity_concurrency: int = 4,
        first_response_timeout_seconds: float = 30.0,
        call: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        self._global = asyncio.Semaphore(max_concurrency)
        self._identity_limit = max_identity_concurrency
        self._identities: dict[tuple[str, str, str, int], asyncio.Semaphore] = {}
        self._identity_users: dict[tuple[str, str, str, int], int] = {}
        self._identities_lock = asyncio.Lock()
        self._first_response_timeout_seconds = first_response_timeout_seconds
        self._call = call

    async def _retain_identity(self, identity_key: tuple[str, str, str, int]) -> asyncio.Semaphore:
        async with self._identities_lock:
            semaphore = self._identities.setdefault(identity_key, asyncio.Semaphore(self._identity_limit))
            self._identity_users[identity_key] = self._identity_users.get(identity_key, 0) + 1
            return semaphore

    async def _release_identity(self, identity_key: tuple[str, str, str, int]) -> None:
        async with self._identities_lock:
            remaining = self._identity_users.get(identity_key, 1) - 1
            if remaining <= 0:
                self._identity_users.pop(identity_key, None)
                self._identities.pop(identity_key, None)
            else:
                self._identity_users[identity_key] = remaining

    async def messages(
        self, *, runtime: RuntimeModel, credential: AnthropicCredential, payload: dict[str, Any]
    ) -> ModelResponse:
        if runtime.provider not in _ANTHROPIC_PROVIDER_ALIASES:
            raise ProviderUnsupportedError(runtime.provider)
        unknown = set(payload) - _ALLOWED_FIELDS - {"model"}
        if unknown:
            raise ValueError(f"unsupported Anthropic Messages fields: {sorted(unknown)}")
        if not isinstance(payload.get("messages"), list) or not isinstance(payload.get("max_tokens"), int):
            raise ValueError("messages and max_tokens are required")
        kwargs = {key: payload[key] for key in _ALLOWED_FIELDS if key in payload}
        kwargs.update(
            model=runtime.model,
            custom_llm_provider="anthropic",
            api_key=credential.api_key,
            api_base=credential.api_base,
        )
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
                call = litellm.anthropic_messages
            value = await asyncio.wait_for(call(**kwargs), timeout=self._first_response_timeout_seconds)
        except BaseException as error:
            await stack.aclose()
            if isinstance(error, TimeoutError):
                raise ProviderTimeoutError("Anthropic request timed out") from error
            if isinstance(error, asyncio.CancelledError):
                raise
            raise ProviderFailureError("Anthropic request failed") from error
        response = _LiteLLMResponse(value, streaming=bool(kwargs.get("stream")))
        original_close = response.close

        async def close_with_limits() -> None:
            try:
                await original_close()
            finally:
                await stack.aclose()

        response.close = close_with_limits  # type: ignore[method-assign]
        return response

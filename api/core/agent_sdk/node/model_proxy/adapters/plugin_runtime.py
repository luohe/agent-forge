"""Dynamic plugin fallback for providers without a built-in LiteLLM adapter."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Generator, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, cast, override

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.node.model_proxy.contracts import ModelResponse, PluginInvocation, RuntimeModel
from core.agent_sdk.node.model_proxy.errors import (
    CredentialUnavailableError,
    ModelCapabilityError,
    ProviderFailureError,
    ProviderTimeoutError,
    ProviderUnsupportedError,
)
from core.helper import encrypter
from core.plugin.impl.exc import (
    PluginDaemonError,
    PluginNotFoundError,
    PluginUniqueIdentifierError,
)
from core.plugin.impl.model_runtime_factory import PluginModelAssembly, create_plugin_model_assembly
from graphon.model_runtime.entities.llm_entities import LLMResult, LLMResultChunk, LLMUsage
from graphon.model_runtime.entities.message_entities import (
    AssistantPromptMessage,
    PromptMessage,
    PromptMessageTool,
    SystemPromptMessage,
    ToolPromptMessage,
    UserPromptMessage,
)
from graphon.model_runtime.entities.model_entities import ModelFeature, ModelType
from graphon.model_runtime.entities.provider_entities import CredentialFormSchema, FormType
from models.provider import ProviderCredential as ProviderCredentialRecord
from models.provider import ProviderModelCredential

_PROVIDER_TYPES = frozenset({"provider", "provider_credential", "provider-credential"})
_MODEL_TYPES = frozenset({"model", "provider_model", "model_credential", "model-credential"})
_STREAM_END = object()


class SchemaDrivenCredentialResolver:
    """Load one exact credential reference and decrypt only schema-declared secrets."""

    def __init__(self, session_factory: Callable[[], AbstractContextManager[Session]]) -> None:
        self._session_factory = session_factory

    def resolve(
        self,
        runtime: RuntimeModel,
        *,
        provider_schema: Iterable[CredentialFormSchema],
        model_schema: Iterable[CredentialFormSchema],
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            if runtime.credential_type in _PROVIDER_TYPES:
                statement = select(ProviderCredentialRecord.encrypted_config).where(
                    ProviderCredentialRecord.id == runtime.credential_ref,
                    ProviderCredentialRecord.tenant_id == runtime.tenant_id,
                    ProviderCredentialRecord.provider_name == runtime.provider,
                )
                credential_schema = provider_schema
            elif runtime.credential_type in _MODEL_TYPES:
                statement = select(ProviderModelCredential.encrypted_config).where(
                    ProviderModelCredential.id == runtime.credential_ref,
                    ProviderModelCredential.tenant_id == runtime.tenant_id,
                    ProviderModelCredential.provider_name == runtime.provider,
                    ProviderModelCredential.model_name == runtime.model,
                    ProviderModelCredential.model_type == ModelType.LLM,
                )
                credential_schema = model_schema
            else:
                raise CredentialUnavailableError("unsupported credential_ref type")
            encrypted = session.scalar(statement)
        credentials = _credential_object(encrypted)
        for field_name in _secret_fields(credential_schema):
            value = credentials.get(field_name)
            if value is None:
                continue
            if not isinstance(value, str):
                raise CredentialUnavailableError(f"credential field {field_name} is invalid")
            try:
                credentials[field_name] = encrypter.decrypt_token(runtime.tenant_id, value)
            except Exception as error:
                raise CredentialUnavailableError(f"credential field {field_name} cannot be decrypted") from error
        return credentials


class PluginRuntimeInvocationResolver:
    """Resolve plugin schema and the credential bound to the immutable snapshot reference."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], AbstractContextManager[Session]],
        assembly_factory: Callable[..., PluginModelAssembly] = create_plugin_model_assembly,
        max_concurrency: int = 16,
    ) -> None:
        self._assembly_factory = assembly_factory
        self._credentials = SchemaDrivenCredentialResolver(session_factory)
        self._semaphore = asyncio.Semaphore(max_concurrency)

    async def resolve(self, runtime: RuntimeModel) -> PluginInvocation:
        async with self._semaphore:
            return await asyncio.to_thread(self._resolve_sync, runtime)

    def _resolve_sync(self, runtime: RuntimeModel) -> PluginInvocation:
        assembly = self._assembly_factory(tenant_id=runtime.tenant_id)
        try:
            provider = assembly.model_provider_factory.get_provider_schema(provider=runtime.provider)
        except PluginDaemonError as error:
            if isinstance(error, (PluginNotFoundError, PluginUniqueIdentifierError)):
                raise ProviderUnsupportedError("plugin provider is unavailable for tenant") from error
            raise ProviderFailureError("plugin provider resolution failed") from error
        except ValueError as error:
            raise ProviderUnsupportedError("plugin provider is unavailable for tenant") from error
        if provider.provider != runtime.provider:
            raise ProviderUnsupportedError("plugin provider is unavailable for tenant")
        provider_forms = (
            provider.provider_credential_schema.credential_form_schemas if provider.provider_credential_schema else []
        )
        model_forms = (
            provider.model_credential_schema.credential_form_schemas if provider.model_credential_schema else []
        )
        credentials = self._credentials.resolve(runtime, provider_schema=provider_forms, model_schema=model_forms)
        try:
            schema = assembly.model_runtime.get_model_schema(
                provider=runtime.provider,
                model_type=ModelType.LLM,
                model=runtime.model,
                credentials=credentials,
            )
        except PluginDaemonError as error:
            if isinstance(error, (PluginNotFoundError, PluginUniqueIdentifierError)):
                raise ProviderUnsupportedError("plugin model schema is unavailable") from error
            raise ProviderFailureError("plugin model schema resolution failed") from error
        except ValueError as error:
            raise ProviderUnsupportedError("plugin model schema is unavailable") from error
        if schema is None:
            raise ProviderUnsupportedError("plugin model schema is unavailable")
        if schema.model_type is not ModelType.LLM:
            raise ModelCapabilityError("plugin model does not expose an LLM schema")
        return PluginInvocation(
            runtime=assembly.model_runtime,
            credentials=credentials,
            features=frozenset(schema.features or []),
        )


@dataclass(slots=True)
class _ToolCallState:
    call_id: str
    name: str
    arguments: str = ""

    def add(self, arguments: str) -> None:
        if not arguments or arguments == self.arguments or self.arguments.startswith(arguments):
            return
        if arguments.startswith(self.arguments):
            self.arguments = arguments
        else:
            self.arguments += arguments


class _PluginStreamBridge:
    """Consume one synchronous generator on one dedicated worker with bounded backpressure."""

    def __init__(
        self,
        generator: Generator[LLMResultChunk, None, None],
        *,
        executor: ThreadPoolExecutor,
        queue_size: int,
    ) -> None:
        self._generator = generator
        self._executor = executor
        self._queue_size = queue_size
        self._stop = threading.Event()
        self._queue: asyncio.Queue[LLMResultChunk | BaseException | object] | None = None
        self._future: asyncio.Future[None] | None = None

    def start(self) -> None:
        if self._future is not None:
            return
        loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self._queue_size)
        self._future = asyncio.wrap_future(self._executor.submit(self._run, loop))

    def _run(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            while not self._stop.is_set():
                chunk = next(self._generator, None)
                if chunk is None:
                    break
                if not self._put(loop, chunk):
                    break
        except BaseException as error:
            self._put(loop, error)
        finally:
            try:
                self._generator.close()
            finally:
                self._put(loop, _STREAM_END)

    def _put(self, loop: asyncio.AbstractEventLoop, item: object) -> bool:
        if self._queue is None or loop.is_closed():
            return False
        pending: Future[None] = asyncio.run_coroutine_threadsafe(self._queue.put(item), loop)
        while True:
            try:
                pending.result(timeout=0.1)
                return True
            except FutureTimeoutError:
                if self._stop.is_set() or loop.is_closed():
                    pending.cancel()
                    return False
            except BaseException:
                return False

    async def next(self) -> LLMResultChunk | None:
        self.start()
        if self._queue is None:
            raise RuntimeError("plugin stream bridge did not start")
        item = await self._queue.get()
        if item is _STREAM_END:
            return None
        if isinstance(item, BaseException):
            raise item
        return cast(LLMResultChunk, item)

    async def close(self) -> bool:
        self._stop.set()
        if self._future is None:
            self.start()
        if self._future is None:
            return True
        try:
            await asyncio.wait_for(asyncio.shield(self._future), timeout=1.0)
        except TimeoutError:
            return False
        return True

    def when_closed(self, callback: Callable[[], None]) -> None:
        if self._future is None:
            self.start()
        if self._future is None or self._future.done():
            callback()
            return
        self._future.add_done_callback(lambda _: callback())


@dataclass(slots=True)
class _PluginResponse(ModelResponse):
    value: LLMResult | Generator[LLMResultChunk, None, None]
    streaming: bool
    model: str
    executor: ThreadPoolExecutor
    release: Callable[[], None]
    queue_size: int
    content_type: str = "application/json"
    _bridge: _PluginStreamBridge | None = field(default=None, init=False)
    _closed: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        if self.streaming:
            self.content_type = "text/event-stream"
            if not isinstance(self.value, LLMResult):
                self._bridge = _PluginStreamBridge(self.value, executor=self.executor, queue_size=self.queue_size)

    @override
    async def json_body(self) -> dict[str, Any]:
        if self.streaming or not isinstance(self.value, LLMResult):
            raise ProviderFailureError("plugin returned an invalid non-stream response")
        return _anthropic_message(self.value, self.model)

    @override
    async def iter_sse(self) -> AsyncIterator[bytes]:
        if not self.streaming or self._bridge is None:
            raise ProviderFailureError("plugin returned an invalid stream response")
        message_id = f"msg_{uuid.uuid4().hex}"
        yield _sse("message_start", {"type": "message_start", "message": _empty_message(message_id, self.model)})
        block_index = 0
        text_open = False
        tool_calls: dict[str, _ToolCallState] = {}
        try:
            while True:
                chunk = await self._bridge.next()
                if chunk is None:
                    break
                message = chunk.delta.message
                text = _text_content(message.content)
                if text:
                    if not text_open:
                        yield _sse(
                            "content_block_start",
                            {
                                "type": "content_block_start",
                                "index": block_index,
                                "content_block": {"type": "text", "text": ""},
                            },
                        )
                        text_open = True
                    yield _sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": block_index,
                            "delta": {"type": "text_delta", "text": text},
                        },
                    )
                for call_index, call in enumerate(message.tool_calls):
                    index_key = f"index:{call_index}"
                    key = call.id or index_key
                    state = tool_calls.get(key)
                    if state is None and call.id:
                        state = tool_calls.pop(index_key, None)
                    if state is None:
                        state = _ToolCallState(call.id, call.function.name)
                    if call.id:
                        state.call_id = call.id
                    if call.function.name:
                        state.name = call.function.name
                    state.add(call.function.arguments)
                    tool_calls[key] = state
                if chunk.delta.finish_reason is not None:
                    if text_open:
                        yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                        block_index += 1
                        text_open = False
                    for event in _tool_call_events(tool_calls.values(), block_index):
                        yield event
                        block_index += event.startswith(b"event: content_block_stop")
                    tool_calls.clear()
                    yield _sse(
                        "message_delta",
                        {
                            "type": "message_delta",
                            "delta": {"stop_reason": _stop_reason(chunk.delta.finish_reason), "stop_sequence": None},
                            "usage": _anthropic_delta_usage(chunk.delta.usage),
                        },
                    )
            if text_open:
                yield _sse("content_block_stop", {"type": "content_block_stop", "index": block_index})
                block_index += 1
            for event in _tool_call_events(tool_calls.values(), block_index):
                yield event
                block_index += event.startswith(b"event: content_block_stop")
            yield _sse("message_stop", {"type": "message_stop"})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            raise ProviderFailureError("plugin model stream failed") from error
        finally:
            await self.close()

    @override
    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._bridge is None or await self._bridge.close():
            self.release()
        else:
            self._bridge.when_closed(self.release)


class PluginRuntimeMessagesAdapter:
    """Translate Anthropic Messages requests using a bounded dedicated plugin pool."""

    def __init__(
        self,
        *,
        max_concurrency: int = 16,
        queue_size: int = 8,
        first_response_timeout_seconds: float = 30,
    ) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._executor = ThreadPoolExecutor(max_workers=max_concurrency, thread_name_prefix="plugin-model-stream")
        self._queue_size = queue_size
        self._first_response_timeout_seconds = first_response_timeout_seconds

    async def messages(
        self, *, runtime: RuntimeModel, invocation: PluginInvocation, payload: dict[str, Any]
    ) -> ModelResponse:
        stream = bool(payload.get("stream"))
        features = invocation.features
        thinking = payload.get("thinking")
        if thinking is not None and thinking.get("type") != "disabled":
            raise ModelCapabilityError("plugin fallback does not support thinking")
        tool_choice = payload.get("tool_choice")
        if not _is_equivalent_auto_tool_choice(tool_choice):
            raise ModelCapabilityError("plugin fallback supports only automatic tool choice")
        if payload.get("tools") and ModelFeature.TOOL_CALL not in features:
            raise ModelCapabilityError("plugin model does not support tool calls")
        if stream and payload.get("tools") and ModelFeature.STREAM_TOOL_CALL not in features:
            raise ModelCapabilityError("plugin model does not support streaming tool calls")
        prompt_messages = _prompt_messages(payload)
        tools = _tools(payload)
        parameters = {key: payload[key] for key in ("max_tokens", "temperature", "top_k", "top_p") if key in payload}
        await self._semaphore.acquire()
        release = self._semaphore.release
        try:
            loop = asyncio.get_running_loop()
            invocation_future = loop.run_in_executor(
                self._executor,
                lambda: invocation.runtime.invoke_llm(
                    provider=runtime.provider,
                    model=runtime.model,
                    credentials=invocation.credentials,
                    model_parameters=parameters,
                    prompt_messages=prompt_messages,
                    tools=tools,
                    stop=payload.get("stop_sequences"),
                    stream=stream,
                    request_metadata={"app_id": runtime.app_id},
                ),
            )
            value = await asyncio.wait_for(invocation_future, timeout=self._first_response_timeout_seconds)
        except TimeoutError as error:
            release()
            raise ProviderTimeoutError("plugin model first response timed out") from error
        except asyncio.CancelledError:
            release()
            raise
        except Exception as error:
            release()
            raise ProviderFailureError("plugin model request failed") from error
        response = _PluginResponse(
            value,
            stream,
            runtime.model,
            self._executor,
            release,
            self._queue_size,
        )
        if not stream:
            release()
            response._closed = True
        return response

    async def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)


def _is_equivalent_auto_tool_choice(tool_choice: Any) -> bool:
    if tool_choice is None or tool_choice == "auto":
        return True
    if not isinstance(tool_choice, dict) or tool_choice.get("type") != "auto":
        return False
    return not tool_choice.get("disable_parallel_tool_use", False)


def _credential_object(encrypted: Any) -> dict[str, Any]:
    if not encrypted:
        raise CredentialUnavailableError("credential reference does not exist for tenant/provider")
    try:
        credentials = json.loads(encrypted) if isinstance(encrypted, str) else encrypted
    except (TypeError, json.JSONDecodeError) as error:
        raise CredentialUnavailableError("credential payload is invalid") from error
    if not isinstance(credentials, dict):
        raise CredentialUnavailableError("credential payload must be an object")
    return dict(credentials)


def _secret_fields(schema: Iterable[CredentialFormSchema]) -> tuple[str, ...]:
    return tuple(field.variable for field in schema if field.type == FormType.SECRET_INPUT)


def _tool_call_events(calls: Iterable[_ToolCallState], start_index: int) -> Iterable[bytes]:
    index = start_index
    for call in calls:
        arguments = call.arguments or "{}"
        _json_arguments(arguments)
        yield _sse(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": index,
                "content_block": {"type": "tool_use", "id": call.call_id, "name": call.name, "input": {}},
            },
        )
        yield _sse(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "input_json_delta", "partial_json": arguments},
            },
        )
        yield _sse("content_block_stop", {"type": "content_block_stop", "index": index})
        index += 1


def _prompt_messages(payload: dict[str, Any]) -> list[PromptMessage]:
    result: list[PromptMessage] = []
    system = payload.get("system")
    if system:
        result.append(SystemPromptMessage(content=_request_text(system)))
    for item in payload["messages"]:
        role = item["role"]
        content = item["content"]
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        text_parts: list[str] = []
        tool_calls: list[AssistantPromptMessage.ToolCall] = []
        tool_results: list[ToolPromptMessage] = []
        for block in blocks:
            if block["type"] == "text" and block.get("text"):
                text_parts.append(block["text"])
            elif role == "assistant" and block["type"] == "tool_use":
                tool_calls.append(
                    AssistantPromptMessage.ToolCall(
                        id=block["id"],
                        type="function",
                        function=AssistantPromptMessage.ToolCall.ToolCallFunction(
                            name=block["name"], arguments=json.dumps(block.get("input") or {}, separators=(",", ":"))
                        ),
                    )
                )
            elif role == "user" and block["type"] == "tool_result":
                tool_results.append(
                    ToolPromptMessage(
                        tool_call_id=block["tool_use_id"], content=_request_text(block.get("content") or "")
                    )
                )
            else:
                raise ModelCapabilityError(f"plugin fallback does not support content block {block['type']}")
        text = "\n".join(text_parts) or None
        if role == "assistant":
            result.append(AssistantPromptMessage(content=text, tool_calls=tool_calls))
        elif text is not None:
            result.append(UserPromptMessage(content=text))
        result.extend(tool_results)
    return result


def _tools(payload: dict[str, Any]) -> list[PromptMessageTool] | None:
    definitions = payload.get("tools")
    if not definitions:
        return None
    tools: list[PromptMessageTool] = []
    for tool in definitions:
        if tool.get("type") is not None:
            raise ModelCapabilityError("plugin fallback supports client tools only")
        tools.append(
            PromptMessageTool(
                name=tool["name"], description=tool.get("description") or "", parameters=tool.get("input_schema") or {}
            )
        )
    return tools


def _anthropic_message(result: LLMResult, model: str) -> dict[str, Any]:
    content: list[dict[str, Any]] = []
    text = _text_content(result.message.content)
    if text:
        content.append({"type": "text", "text": text})
    content.extend(
        {
            "type": "tool_use",
            "id": call.id,
            "name": call.function.name,
            "input": _json_arguments(call.function.arguments),
        }
        for call in result.message.tool_calls
    )
    return {
        "id": result.id or f"msg_{uuid.uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": "tool_use" if result.message.tool_calls else "end_turn",
        "stop_sequence": None,
        "usage": _anthropic_usage(result.usage),
    }


def _empty_message(message_id: str, model: str) -> dict[str, Any]:
    return {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 0, "output_tokens": 0},
    }


def _request_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block.get("text") or "" for block in content if block.get("type") == "text")
    return str(content)


def _text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(getattr(item, "data", "") for item in content)
    return ""


def _json_arguments(arguments: str) -> Any:
    try:
        return json.loads(arguments or "{}")
    except json.JSONDecodeError as error:
        raise ProviderFailureError("plugin returned invalid tool arguments") from error


def _anthropic_usage(usage: LLMUsage | None) -> dict[str, int]:
    return {
        "input_tokens": usage.prompt_tokens if usage is not None else 0,
        "output_tokens": usage.completion_tokens if usage is not None else 0,
    }


def _anthropic_delta_usage(usage: LLMUsage | None) -> dict[str, int]:
    """Anthropic message_delta usage reports output totals only."""
    return {"output_tokens": usage.completion_tokens if usage is not None else 0}


def _stop_reason(reason: str) -> str:
    return {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use", "tool_call": "tool_use"}.get(
        reason, "end_turn"
    )


def _sse(event: str, data: dict[str, Any]) -> bytes:
    encoded = json.dumps(data, separators=(",", ":")).encode()
    return b"event: " + event.encode() + b"\ndata: " + encoded + b"\n\n"

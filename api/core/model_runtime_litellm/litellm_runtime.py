"""`LiteLLMModelRuntime`：配置库条目的 graphon 运行时实现（ADR-5）。

实现 graphon 的 LLM/text-embedding/rerank/speech2text 四个运行时协议；TTS 与
moderation 正向链路未实现（ADR-8），对应方法抛出明确的 NotImplementedError。
所有出站调用经注入的 SSRF 绑定 httpx 客户端（与 Node 侧 model_proxy 同出口策略）；
异常在进入 graphon `AIModel._transform_invoke_error` 前先归一到 `InvokeError` 族
（与 model_proxy `_map_provider_error` 同语义词典，见 errors.py）。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Generator, Mapping, Sequence
from decimal import Decimal
from typing import IO, Any, Literal, overload

import httpx
import litellm
from litellm.llms.custom_httpx.http_handler import HTTPHandler

from core.model_config.capabilities import effective_model_schema
from core.model_runtime_litellm.entities import ResolvedModelConfig
from core.model_runtime_litellm.errors import map_litellm_invoke_error
from graphon.model_runtime.entities.llm_entities import LLMResult, LLMResultChunk, LLMResultChunkDelta, LLMUsage
from graphon.model_runtime.entities.message_entities import (
    AssistantPromptMessage,
    ImagePromptMessageContent,
    PromptMessage,
    PromptMessageTool,
    TextPromptMessageContent,
    ToolPromptMessage,
    UserPromptMessage,
)
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.entities.provider_entities import ProviderEntity
from graphon.model_runtime.entities.rerank_entities import MultimodalRerankInput, RerankDocument, RerankResult
from graphon.model_runtime.entities.text_embedding_entities import EmbeddingInputType, EmbeddingResult, EmbeddingUsage
from graphon.model_runtime.errors.invoke import InvokeServerUnavailableError

litellm.suppress_debug_info = True
litellm.redact_messages_in_exceptions = True

logger = logging.getLogger(__name__)


def _text_of(content: str | Sequence | None) -> str:
    """把 prompt content 折叠成纯文本（token 估算兜底用）。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "".join(part.data for part in content if isinstance(part, TextPromptMessageContent))


def _content_parts(message: PromptMessage) -> list[dict[str, Any]] | str:
    """graphon 多模态 content → OpenAI Chat Completions parts。

    本期支持 text + image；document/audio/video 明确拒绝（静默丢弃比报错更难排查）。
    """
    content = message.content
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts: list[dict[str, Any]] = []
    for part in content:
        if isinstance(part, TextPromptMessageContent):
            parts.append({"type": "text", "text": part.data})
        elif isinstance(part, ImagePromptMessageContent):
            parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": part.data, "detail": part.detail.value},
                }
            )
        else:
            raise ValueError(f"prompt content type {part.type} is not supported by the LiteLLM runtime")
    return parts


def _message_to_chat_dict(message: PromptMessage) -> dict[str, Any]:
    payload: dict[str, Any] = {"role": message.role.value}
    if isinstance(message, ToolPromptMessage):
        payload["content"] = _text_of(message.content)
        payload["tool_call_id"] = message.tool_call_id
    else:
        payload["content"] = _content_parts(message)
    if isinstance(message, AssistantPromptMessage) and message.tool_calls:
        payload["tool_calls"] = [
            {
                "id": tool_call.id,
                "type": tool_call.type or "function",
                "function": {"name": tool_call.function.name, "arguments": tool_call.function.arguments},
            }
            for tool_call in message.tool_calls
        ]
    if message.name:
        payload["name"] = message.name
    return payload


def _tools_to_chat_dicts(tools: Sequence[PromptMessageTool]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": tool.name, "description": tool.description, "parameters": tool.parameters},
        }
        for tool in tools
    ]


def _tool_call_deltas(raw_tool_calls: Any) -> list[AssistantPromptMessage.ToolCall]:
    tool_calls: list[AssistantPromptMessage.ToolCall] = []
    for raw in raw_tool_calls or []:
        raw = raw if isinstance(raw, dict) else raw.model_dump(mode="json")
        function = raw.get("function") or {}
        tool_calls.append(
            AssistantPromptMessage.ToolCall(
                id=raw.get("id") or "",
                type=raw.get("type") or "function",
                function=AssistantPromptMessage.ToolCall.ToolCallFunction(
                    name=function.get("name") or "",
                    arguments=function.get("arguments") or "",
                ),
            )
        )
    return tool_calls


def _usage_from_litellm(usage: Any, *, latency: float) -> LLMUsage:
    if usage is None:
        return LLMUsage.empty_usage()
    raw = usage if isinstance(usage, dict) else usage.model_dump(mode="json")
    return LLMUsage.from_metadata(
        {
            "prompt_tokens": raw.get("prompt_tokens") or 0,
            "completion_tokens": raw.get("completion_tokens") or 0,
            "total_tokens": raw.get("total_tokens") or 0,
            "latency": latency,
        }
    )


class LiteLLMModelRuntime:
    """单条目配置库运行时：同一实例服务全部 6 类 model_type 的 graphon 协议面。

    构造即绑定解析后的配置（`ResolvedModelConfig`）；协议方法传入的 `provider`
    /`model`/`credentials` 参数只为满足 graphon 协议形状，真实身份与凭据以配置为准。
    """

    def __init__(self, *, config: ResolvedModelConfig, http_client: httpx.Client | None) -> None:
        self._config = config
        self._http_client = http_client
        if http_client is not None and config.litellm_provider == "openai":
            # openai 协议走 OpenAI SDK：其 httpx client 取自 litellm 全局同步会话
            # （与 Node 侧 async 路径的 `litellm.aclient_session` 同机制）。
            litellm.client_session = http_client

    # ------------------------------------------------------------------
    # ModelProviderRuntime 基础面
    # ------------------------------------------------------------------

    def fetch_model_providers(self) -> Sequence[ProviderEntity]:
        return ()

    def get_provider_icon(self, *, provider: str, icon_type: str, lang: str) -> tuple[bytes, str]:
        raise NotImplementedError("config library providers have no plugin icons")

    def validate_provider_credentials(self, *, provider: str, credentials: dict[str, Any]) -> None:
        raise NotImplementedError("config library has no provider-level credentials")

    def get_model_schema(self, *, provider: str, model_type: ModelType, model: str, credentials: dict[str, Any]):
        # ADR-6 能力兜底链：配置覆盖 > litellm 内置库 > 保守默认。
        return effective_model_schema(
            model=self._config.model,
            litellm_provider=self._config.litellm_provider,
            model_type=self._config.model_type,
            override=self._config.model_info,
        )

    def validate_model_credentials(
        self, *, provider: str, model_type: ModelType, model: str, credentials: dict[str, Any]
    ) -> None:
        """对端点做最小真实探测（LLM 一发 ping / embedding 短文本 / rerank 单对）。

        供契约 §6 validate 端点复用；TTS/moderation/speech2text 条目不支持探测。
        """
        match self._config.model_type:
            case ModelType.LLM:
                self.invoke_llm(
                    provider=provider,
                    model=model,
                    credentials=credentials,
                    model_parameters={"max_tokens": 1},
                    prompt_messages=[UserPromptMessage(content="ping")],
                    tools=None,
                    stop=None,
                    stream=False,
                )
            case ModelType.TEXT_EMBEDDING:
                self.invoke_text_embedding(
                    provider=provider,
                    model=model,
                    credentials=credentials,
                    texts=["ping"],
                    input_type=EmbeddingInputType.DOCUMENT,
                )
            case ModelType.RERANK:
                self.invoke_rerank(
                    provider=provider,
                    model=model,
                    credentials=credentials,
                    query="ping",
                    docs=["pong"],
                    score_threshold=None,
                    top_n=None,
                )
            case _:
                raise ValueError(f"model type {self._config.model_type.value} does not support endpoint probing")

    # ------------------------------------------------------------------
    # 出站装配
    # ------------------------------------------------------------------

    def _base_kwargs(self) -> dict[str, Any]:
        config = self._config
        kwargs: dict[str, Any] = {
            "model": config.model,
            "custom_llm_provider": config.litellm_provider,
            "api_key": config.api_key,
            "drop_params": True,
            "num_retries": 0,
        }
        if config.api_base:
            kwargs["api_base"] = config.api_base
        if config.extra_headers:
            kwargs["extra_headers"] = dict(config.extra_headers)
        if self._http_client is not None and config.litellm_provider != "openai":
            # 非 openai 家族（anthropic/gemini/…）走 litellm 自有 HTTP handler。
            kwargs["client"] = HTTPHandler(client=self._http_client)
        return kwargs

    # ------------------------------------------------------------------
    # LLM
    # ------------------------------------------------------------------

    @overload
    def invoke_llm(self, *, stream: Literal[False], **kwargs: Any) -> LLMResult: ...

    @overload
    def invoke_llm(self, *, stream: Literal[True], **kwargs: Any) -> Generator[LLMResultChunk, None, None]: ...

    def invoke_llm(
        self,
        *,
        provider: str,
        model: str,
        credentials: dict[str, Any],
        model_parameters: dict[str, Any],
        prompt_messages: Sequence[PromptMessage],
        tools: list[PromptMessageTool] | None,
        stop: Sequence[str] | None,
        stream: bool,
        request_metadata: Mapping[str, object] | None = None,
    ) -> LLMResult | Generator[LLMResultChunk, None, None]:
        kwargs = self._base_kwargs()
        # 条目默认参数打底，调用侧 model_parameters 优先。
        kwargs.update(self._config.default_model_parameters or {})
        kwargs.update(model_parameters or {})
        kwargs["messages"] = [_message_to_chat_dict(message) for message in prompt_messages]
        if tools:
            kwargs["tools"] = _tools_to_chat_dicts(tools)
        if stop:
            kwargs["stop"] = list(stop)
        if stream:
            kwargs["stream"] = True
            kwargs["stream_options"] = {"include_usage": True}
            return self._stream_completion(kwargs)
        return self._completion(kwargs)

    def invoke_llm_with_structured_output(self, **kwargs: Any):
        raise NotImplementedError("structured output is not implemented for the LiteLLM runtime")

    def _completion(self, kwargs: dict[str, Any]) -> LLMResult:
        started_at = time.perf_counter()
        try:
            response = litellm.completion(**kwargs)
        except Exception as error:
            raise map_litellm_invoke_error(error) from error
        if not response.choices:
            # 网关异常空响应：归一到 InvokeError 族，避免 IndexError 逃逸出既有错误映射。
            raise InvokeServerUnavailableError(description="upstream returned an empty completion (no choices)")
        choice = response.choices[0]
        message = choice.message if not isinstance(choice, dict) else choice["message"]
        raw_message = message if isinstance(message, dict) else message.model_dump(mode="json")
        return LLMResult(
            model=self._config.model,
            message=AssistantPromptMessage(
                content=raw_message.get("content") or "",
                tool_calls=_tool_call_deltas(raw_message.get("tool_calls")),
            ),
            usage=_usage_from_litellm(getattr(response, "usage", None), latency=time.perf_counter() - started_at),
            system_fingerprint=getattr(response, "system_fingerprint", None),
            reasoning_content=raw_message.get("reasoning_content"),
        )

    def _stream_completion(self, kwargs: dict[str, Any]) -> Generator[LLMResultChunk, None, None]:
        started_at = time.perf_counter()
        try:
            stream = litellm.completion(**kwargs)
        except Exception as error:
            raise map_litellm_invoke_error(error) from error
        try:
            for part in stream:
                raw = part if isinstance(part, dict) else part.model_dump(mode="json")
                choices = raw.get("choices") or []
                choice = choices[0] if choices else {}
                delta = choice.get("delta") or {}
                yield LLMResultChunk(
                    model=self._config.model,
                    system_fingerprint=raw.get("system_fingerprint"),
                    delta=LLMResultChunkDelta(
                        index=choice.get("index") or 0,
                        message=AssistantPromptMessage(
                            content=delta.get("content") or "",
                            tool_calls=_tool_call_deltas(delta.get("tool_calls")),
                        ),
                        usage=(
                            _usage_from_litellm(raw.get("usage"), latency=time.perf_counter() - started_at)
                            if raw.get("usage")
                            else None
                        ),
                        finish_reason=choice.get("finish_reason"),
                    ),
                )
        except Exception as error:
            raise map_litellm_invoke_error(error) from error

    def get_llm_num_tokens(
        self,
        *,
        provider: str,
        model_type: ModelType,
        model: str,
        credentials: dict[str, Any],
        prompt_messages: Sequence[PromptMessage],
        tools: Sequence[PromptMessageTool] | None,
    ) -> int:
        messages = [_message_to_chat_dict(message) for message in prompt_messages]
        try:
            return int(
                litellm.token_counter(
                    model=self._config.model,
                    custom_llm_provider=self._config.litellm_provider,
                    messages=messages,
                    tools=_tools_to_chat_dicts(tools) if tools else None,
                )
            )
        except Exception:
            # 未知模型 tokenizer 兜底：4 字符约 1 token 的保守估算。
            logger.info("token_counter miss", extra={"model": self._config.model})
            return max(1, sum(len(_text_of(message.content)) for message in prompt_messages) // 4)

    # ------------------------------------------------------------------
    # Text embedding
    # ------------------------------------------------------------------

    def invoke_text_embedding(
        self,
        *,
        provider: str,
        model: str,
        credentials: dict[str, Any],
        texts: list[str],
        input_type: EmbeddingInputType,
        request_metadata: Mapping[str, object] | None = None,
    ) -> EmbeddingResult:
        started_at = time.perf_counter()
        try:
            response = litellm.embedding(**{**self._base_kwargs(), "input": list(texts)})
        except Exception as error:
            raise map_litellm_invoke_error(error) from error
        raw_usage = response.usage if isinstance(response.usage, dict) else response.usage.model_dump(mode="json")
        return EmbeddingResult(
            model=self._config.model,
            embeddings=[list(item["embedding"]) for item in response.data],
            usage=EmbeddingUsage(
                tokens=raw_usage.get("prompt_tokens") or raw_usage.get("total_tokens") or 0,
                total_tokens=raw_usage.get("total_tokens") or 0,
                unit_price=Decimal(0),
                price_unit=Decimal(0),
                total_price=Decimal(0),
                currency="USD",
                latency=time.perf_counter() - started_at,
            ),
        )

    def invoke_multimodal_embedding(self, **kwargs: Any):
        raise NotImplementedError("multimodal embedding is not implemented for the LiteLLM runtime")

    def get_text_embedding_num_tokens(
        self, *, provider: str, model: str, credentials: dict[str, Any], texts: list[str]
    ) -> list[int]:
        counts: list[int] = []
        for text in texts:
            try:
                counts.append(
                    int(
                        litellm.token_counter(
                            model=self._config.model, custom_llm_provider=self._config.litellm_provider, text=text
                        )
                    )
                )
            except Exception:
                counts.append(max(1, len(text) // 4))
        return counts

    # ------------------------------------------------------------------
    # Rerank
    # ------------------------------------------------------------------

    def invoke_rerank(
        self,
        *,
        provider: str,
        model: str,
        credentials: dict[str, Any],
        query: str,
        docs: list[str],
        score_threshold: float | None,
        top_n: int | None,
        request_metadata: Mapping[str, object] | None = None,
    ) -> RerankResult:
        kwargs = {**self._base_kwargs(), "query": query, "documents": list(docs)}
        if top_n:
            kwargs["top_n"] = top_n
        try:
            response = litellm.rerank(**kwargs)
        except Exception as error:
            raise map_litellm_invoke_error(error) from error
        documents: list[RerankDocument] = []
        for item in response.results:
            raw = item if isinstance(item, dict) else item.model_dump(mode="json")
            index = raw.get("index", 0)
            score = float(raw.get("relevance_score") or 0.0)
            if score_threshold is not None and score < score_threshold:
                continue
            documents.append(
                RerankDocument(index=index, text=docs[index] if 0 <= index < len(docs) else "", score=score)
            )
        return RerankResult(model=self._config.model, docs=documents)

    def invoke_multimodal_rerank(
        self,
        *,
        provider: str,
        model: str,
        credentials: dict[str, Any],
        query: MultimodalRerankInput,
        docs: list[MultimodalRerankInput],
        score_threshold: float | None,
        top_n: int | None,
        request_metadata: Mapping[str, object] | None = None,
    ) -> RerankResult:
        raise NotImplementedError("multimodal rerank is not implemented for the LiteLLM runtime")

    # ------------------------------------------------------------------
    # Speech to text
    # ------------------------------------------------------------------

    def invoke_speech_to_text(
        self,
        *,
        provider: str,
        model: str,
        credentials: dict[str, Any],
        file: IO[bytes],
        request_metadata: Mapping[str, object] | None = None,
    ) -> str:
        try:
            response = litellm.transcription(**{**self._base_kwargs(), "file": file})
        except Exception as error:
            raise map_litellm_invoke_error(error) from error
        return response.text

    # ------------------------------------------------------------------
    # TTS / moderation（ADR-8：正向链路未实现）
    # ------------------------------------------------------------------

    def invoke_tts(self, **kwargs: Any):
        raise NotImplementedError("TTS is not implemented for the config library (ADR-8)")

    def get_tts_model_voices(self, **kwargs: Any):
        raise NotImplementedError("TTS is not implemented for the config library (ADR-8)")

    def invoke_moderation(self, **kwargs: Any):
        raise NotImplementedError("moderation is not implemented for the config library (ADR-8)")

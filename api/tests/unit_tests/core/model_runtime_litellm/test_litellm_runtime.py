"""LiteLLMModelRuntime（ADR-5）单测：litellm 调用层全 mock，钉 graphon 实体映射。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import litellm
import pytest
from litellm.llms.custom_httpx.http_handler import HTTPHandler
from litellm.types.utils import Usage

from core.model_runtime_litellm.entities import ResolvedModelConfig
from core.model_runtime_litellm.litellm_runtime import (
    LiteLLMModelRuntime,
    _message_to_chat_dict,
)
from graphon.model_runtime.entities.llm_entities import LLMResult, LLMResultChunk
from graphon.model_runtime.entities.message_entities import (
    AssistantPromptMessage,
    DocumentPromptMessageContent,
    ImagePromptMessageContent,
    PromptMessageTool,
    SystemPromptMessage,
    TextPromptMessageContent,
    ToolPromptMessage,
    UserPromptMessage,
)
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.entities.text_embedding_entities import EmbeddingInputType
from graphon.model_runtime.errors.invoke import (
    InvokeAuthorizationError,
    InvokeBadRequestError,
    InvokeConnectionError,
    InvokeRateLimitError,
    InvokeServerUnavailableError,
)


@pytest.fixture(autouse=True)
def _restore_litellm_globals():
    original = litellm.client_session
    yield
    litellm.client_session = original


def _config(**overrides: Any) -> ResolvedModelConfig:
    base: dict[str, Any] = {
        "id": "cfg-1",
        "name": "glm-prod",
        "model_type": ModelType.LLM,
        "litellm_provider": "openai",
        "model": "GLM-5.2",
        "api_key": "sk-live",
        "api_base": "https://gateway.example/v1",
        "extra_headers": {"APP-Code": "Dify2025"},
        "default_model_parameters": None,
        "model_info": None,
    }
    base.update(overrides)
    return ResolvedModelConfig(**base)


def _runtime(config: ResolvedModelConfig | None = None, *, http_client=None) -> LiteLLMModelRuntime:
    return LiteLLMModelRuntime(config=config or _config(), http_client=http_client)


class TestMessageMapping:
    def test_system_and_plain_user_messages(self) -> None:
        assert _message_to_chat_dict(SystemPromptMessage(content="sys")) == {"role": "system", "content": "sys"}
        assert _message_to_chat_dict(UserPromptMessage(content="hi", name="boss")) == {
            "role": "user",
            "content": "hi",
            "name": "boss",
        }

    def test_user_multimodal_content_maps_to_openai_parts(self) -> None:
        message = UserPromptMessage(
            content=[
                TextPromptMessageContent(data="look at this"),
                ImagePromptMessageContent(
                    data="",
                    url="https://cdn.example/a.png",
                    mime_type="image/png",
                    format="png",
                ),
            ]
        )
        payload = _message_to_chat_dict(message)
        assert payload["content"] == [
            {"type": "text", "text": "look at this"},
            {"type": "image_url", "image_url": {"url": "https://cdn.example/a.png", "detail": "low"}},
        ]

    def test_assistant_tool_calls_and_tool_message(self) -> None:
        assistant = AssistantPromptMessage(
            content="",
            tool_calls=[
                AssistantPromptMessage.ToolCall(
                    id="call-1",
                    type="function",
                    function=AssistantPromptMessage.ToolCall.ToolCallFunction(name="search", arguments='{"q": "x"}'),
                )
            ],
        )
        assert _message_to_chat_dict(assistant) == {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": "call-1", "type": "function", "function": {"name": "search", "arguments": '{"q": "x"}'}}
            ],
        }
        tool = ToolPromptMessage(content="result", tool_call_id="call-1", name="search")
        assert _message_to_chat_dict(tool) == {
            "role": "tool",
            "content": "result",
            "tool_call_id": "call-1",
            "name": "search",
        }

    def test_unsupported_content_type_is_rejected(self) -> None:
        message = UserPromptMessage(
            content=[
                DocumentPromptMessageContent(data="", base64_data="abc", mime_type="application/pdf", format="pdf")
            ]
        )
        with pytest.raises(ValueError, match="not supported"):
            _message_to_chat_dict(message)


def _fake_completion_response(*, tool_calls: list[dict] | None = None, reasoning: str | None = None):
    message: dict[str, Any] = {"content": "hello back", "role": "assistant"}
    if tool_calls:
        message["tool_calls"] = tool_calls
    if reasoning:
        message["reasoning_content"] = reasoning
    usage = Usage(prompt_tokens=3, completion_tokens=5, total_tokens=8)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=usage,
        system_fingerprint="fp-1",
    )


class TestInvokeLLM:
    def test_non_stream_maps_result_and_kwargs(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(default_model_parameters={"temperature": 0.5, "max_tokens": 128})
        runtime = _runtime(config, http_client=Mock())
        captured: dict[str, Any] = {}

        def fake_completion(**kwargs):
            captured.update(kwargs)
            return _fake_completion_response(reasoning="thought")

        monkeypatch.setattr(litellm, "completion", fake_completion)
        result = runtime.invoke_llm(
            provider=config.litellm_provider,
            model=config.model,
            credentials={},
            model_parameters={"temperature": 0.1},
            prompt_messages=[
                SystemPromptMessage(content="sys"),
                UserPromptMessage(content="hi"),
            ],
            tools=[PromptMessageTool(name="search", description="d", parameters={"type": "object"})],
            stop=["END"],
            stream=False,
        )

        assert isinstance(result, LLMResult)
        assert result.message.content == "hello back"
        assert result.usage.prompt_tokens == 3
        assert result.usage.completion_tokens == 5
        assert result.system_fingerprint == "fp-1"
        assert result.reasoning_content == "thought"
        assert captured["model"] == "GLM-5.2"
        assert captured["custom_llm_provider"] == "openai"
        assert captured["api_key"] == "sk-live"
        assert captured["api_base"] == "https://gateway.example/v1"
        assert captured["extra_headers"] == {"APP-Code": "Dify2025"}
        assert captured["drop_params"] is True
        assert captured["num_retries"] == 0
        # 条目默认参数打底，调用侧覆盖。
        assert captured["temperature"] == 0.1
        assert captured["max_tokens"] == 128
        assert captured["messages"] == [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        assert captured["tools"] == [
            {"type": "function", "function": {"name": "search", "description": "d", "parameters": {"type": "object"}}}
        ]
        assert captured["stop"] == ["END"]

    def test_empty_choices_maps_to_invoke_error_not_index_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """网关异常空响应（choices=[]）必须归入 InvokeError 族，IndexError 不得逃逸。"""
        runtime = _runtime()
        monkeypatch.setattr(
            litellm,
            "completion",
            lambda **kwargs: SimpleNamespace(choices=[], usage=None, system_fingerprint=None),
        )

        with pytest.raises(InvokeServerUnavailableError):
            runtime.invoke_llm(
                provider="openai",
                model="GLM-5.2",
                credentials={},
                model_parameters={},
                prompt_messages=[UserPromptMessage(content="hi")],
                tools=None,
                stop=None,
                stream=False,
            )

    def test_non_stream_maps_tool_calls(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime()
        monkeypatch.setattr(
            litellm,
            "completion",
            lambda **kwargs: _fake_completion_response(
                tool_calls=[{"id": "call-9", "type": "function", "function": {"name": "f", "arguments": "{}"}}]
            ),
        )

        result = runtime.invoke_llm(
            provider="openai",
            model="GLM-5.2",
            credentials={},
            model_parameters={},
            prompt_messages=[UserPromptMessage(content="hi")],
            tools=None,
            stop=None,
            stream=False,
        )

        assert len(result.message.tool_calls) == 1
        assert result.message.tool_calls[0].id == "call-9"
        assert result.message.tool_calls[0].function.name == "f"

    def test_stream_translates_chunks_and_final_usage(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime()
        parts = [
            {
                "system_fingerprint": "fp-1",
                "choices": [{"index": 0, "delta": {"content": "he"}, "finish_reason": None}],
            },
            {
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {"id": "call-1", "type": "function", "function": {"name": "search", "arguments": "{"}}
                            ]
                        },
                        "finish_reason": None,
                    }
                ]
            },
            {
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8},
            },
        ]
        captured: dict[str, Any] = {}

        def fake_completion(**kwargs):
            captured.update(kwargs)
            return iter(parts)

        monkeypatch.setattr(litellm, "completion", fake_completion)
        chunks = list(
            runtime.invoke_llm(
                provider="openai",
                model="GLM-5.2",
                credentials={},
                model_parameters={},
                prompt_messages=[UserPromptMessage(content="hi")],
                tools=None,
                stop=None,
                stream=True,
            )
        )

        assert captured["stream"] is True
        assert captured["stream_options"] == {"include_usage": True}
        assert len(chunks) == 3
        assert all(isinstance(chunk, LLMResultChunk) for chunk in chunks)
        assert chunks[0].delta.message.content == "he"
        assert chunks[0].system_fingerprint == "fp-1"
        tool_delta = chunks[1].delta.message.tool_calls[0]
        assert tool_delta.id == "call-1"
        assert tool_delta.function.arguments == "{"
        assert chunks[2].delta.finish_reason == "stop"
        assert chunks[2].delta.usage is not None
        assert chunks[2].delta.usage.total_tokens == 8

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (litellm.RateLimitError("rl", llm_provider="openai", model="m"), InvokeRateLimitError),
            (litellm.AuthenticationError("auth", llm_provider="openai", model="m"), InvokeAuthorizationError),
            (litellm.BadRequestError("bad", llm_provider="openai", model="m"), InvokeBadRequestError),
            (TimeoutError("t"), InvokeConnectionError),
        ],
    )
    def test_error_mapping_matches_proxy_dictionary(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception, expected: type[Exception]
    ) -> None:
        runtime = _runtime()

        def raise_error(**kwargs):
            raise error

        monkeypatch.setattr(litellm, "completion", raise_error)
        with pytest.raises(expected):
            runtime.invoke_llm(
                provider="openai",
                model="GLM-5.2",
                credentials={},
                model_parameters={},
                prompt_messages=[UserPromptMessage(content="hi")],
                tools=None,
                stop=None,
                stream=False,
            )

    def test_extra_headers_copied_and_optional_fields_omitted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(api_base=None, extra_headers=None)
        runtime = _runtime(config)
        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            litellm, "completion", lambda **kwargs: captured.update(kwargs) or _fake_completion_response()
        )

        runtime.invoke_llm(
            provider="openai",
            model="GLM-5.2",
            credentials={},
            model_parameters={},
            prompt_messages=[UserPromptMessage(content="hi")],
            tools=None,
            stop=None,
            stream=False,
        )

        assert "api_base" not in captured
        assert "extra_headers" not in captured
        assert "tools" not in captured
        assert "stop" not in captured


class TestOutboundClientBinding:
    def test_openai_provider_uses_litellm_client_session(self) -> None:
        litellm.client_session = None
        client = Mock()

        _runtime(_config(litellm_provider="openai"), http_client=client)

        assert litellm.client_session is client

    def test_non_openai_provider_wraps_handler_per_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = Mock()
        runtime = _runtime(_config(litellm_provider="anthropic", model="claude-sonnet-4"), http_client=client)
        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            litellm, "completion", lambda **kwargs: captured.update(kwargs) or _fake_completion_response()
        )

        runtime.invoke_llm(
            provider="anthropic",
            model="claude-sonnet-4",
            credentials={},
            model_parameters={},
            prompt_messages=[UserPromptMessage(content="hi")],
            tools=None,
            stop=None,
            stream=False,
        )

        handler = captured["client"]
        assert isinstance(handler, HTTPHandler)
        assert handler.client is client

    def test_no_client_means_no_binding(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(_config(litellm_provider="anthropic"), http_client=None)
        captured: dict[str, Any] = {}
        monkeypatch.setattr(
            litellm, "completion", lambda **kwargs: captured.update(kwargs) or _fake_completion_response()
        )

        runtime.invoke_llm(
            provider="anthropic",
            model="GLM-5.2",
            credentials={},
            model_parameters={},
            prompt_messages=[UserPromptMessage(content="hi")],
            tools=None,
            stop=None,
            stream=False,
        )

        assert "client" not in captured


class TestNumTokensAndSchema:
    def test_get_llm_num_tokens_uses_litellm_counter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime()
        monkeypatch.setattr(litellm, "token_counter", lambda **kwargs: 42)

        assert (
            runtime.get_llm_num_tokens(
                provider="openai",
                model_type=ModelType.LLM,
                model="GLM-5.2",
                credentials={},
                prompt_messages=[UserPromptMessage(content="hi")],
                tools=None,
            )
            == 42
        )

    def test_get_llm_num_tokens_falls_back_on_unknown_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime()

        def explode(**kwargs):
            raise ValueError("unknown model")

        monkeypatch.setattr(litellm, "token_counter", explode)
        count = runtime.get_llm_num_tokens(
            provider="openai",
            model_type=ModelType.LLM,
            model="GLM-5.2",
            credentials={},
            prompt_messages=[UserPromptMessage(content="x" * 40)],
            tools=None,
        )
        assert count == 10

    def test_get_model_schema_uses_capability_fallback_chain(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(model_info={"max_input_tokens": 9999})
        runtime = _runtime(config)
        seen: dict[str, Any] = {}

        def fake_schema(**kwargs):
            seen.update(kwargs)
            return "SCHEMA"

        monkeypatch.setattr("core.model_runtime_litellm.litellm_runtime.effective_model_schema", fake_schema)

        assert (
            runtime.get_model_schema(provider="openai", model_type=ModelType.LLM, model="whatever", credentials={})
            == "SCHEMA"
        )
        assert seen == {
            "model": "GLM-5.2",
            "litellm_provider": "openai",
            "model_type": ModelType.LLM,
            "override": {"max_input_tokens": 9999},
        }


class TestEmbedding:
    def test_invoke_text_embedding_maps_result(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(model_type=ModelType.TEXT_EMBEDDING, model="bge-m3")
        runtime = _runtime(config)
        captured: dict[str, Any] = {}

        def fake_embedding(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                data=[{"embedding": [0.1, 0.2]}, {"embedding": [0.3]}],
                usage={"prompt_tokens": 7, "total_tokens": 7},
            )

        monkeypatch.setattr(litellm, "embedding", fake_embedding)
        result = runtime.invoke_text_embedding(
            provider="openai",
            model="bge-m3",
            credentials={},
            texts=["alpha", "beta"],
            input_type=EmbeddingInputType.DOCUMENT,
        )

        assert captured["input"] == ["alpha", "beta"]
        assert captured["model"] == "bge-m3"
        assert result.model == "bge-m3"
        assert result.embeddings == [[0.1, 0.2], [0.3]]
        assert result.usage.tokens == 7

    def test_multimodal_embedding_is_not_implemented(self) -> None:
        runtime = _runtime(_config(model_type=ModelType.TEXT_EMBEDDING))
        with pytest.raises(NotImplementedError):
            runtime.invoke_multimodal_embedding()

    def test_get_text_embedding_num_tokens_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(_config(model_type=ModelType.TEXT_EMBEDDING))

        def explode(**kwargs):
            raise ValueError("unknown")

        monkeypatch.setattr(litellm, "token_counter", explode)
        assert runtime.get_text_embedding_num_tokens(
            provider="openai", model="m", credentials={}, texts=["abcd" * 4]
        ) == [4]


class TestRerank:
    def test_invoke_rerank_maps_and_filters(self, monkeypatch: pytest.MonkeyPatch) -> None:
        config = _config(model_type=ModelType.RERANK, model="bge-reranker")
        runtime = _runtime(config)
        captured: dict[str, Any] = {}

        def fake_rerank(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                results=[
                    {"index": 1, "relevance_score": 0.9},
                    {"index": 0, "relevance_score": 0.3},
                ]
            )

        monkeypatch.setattr(litellm, "rerank", fake_rerank)
        result = runtime.invoke_rerank(
            provider="openai",
            model="bge-reranker",
            credentials={},
            query="q",
            docs=["doc-a", "doc-b"],
            score_threshold=0.5,
            top_n=2,
        )

        assert captured["query"] == "q"
        assert captured["documents"] == ["doc-a", "doc-b"]
        assert captured["top_n"] == 2
        assert len(result.docs) == 1
        assert result.docs[0].index == 1
        assert result.docs[0].text == "doc-b"
        assert result.docs[0].score == 0.9

    def test_top_n_omitted_when_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(_config(model_type=ModelType.RERANK))
        captured: dict[str, Any] = {}
        monkeypatch.setattr(litellm, "rerank", lambda **kwargs: captured.update(kwargs) or SimpleNamespace(results=[]))

        runtime.invoke_rerank(
            provider="openai", model="m", credentials={}, query="q", docs=["a"], score_threshold=None, top_n=None
        )

        assert "top_n" not in captured


class TestSpeechToText:
    def test_invoke_speech_to_text_returns_text(self, monkeypatch: pytest.MonkeyPatch) -> None:
        runtime = _runtime(_config(model_type=ModelType.SPEECH2TEXT, model="whisper-1"))
        captured: dict[str, Any] = {}

        def fake_transcription(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(text="你好世界")

        monkeypatch.setattr(litellm, "transcription", fake_transcription)
        file_obj = Mock()
        text = runtime.invoke_speech_to_text(provider="openai", model="whisper-1", credentials={}, file=file_obj)

        assert captured["file"] is file_obj
        assert text == "你好世界"


class TestUnimplementedTypesAndProbing:
    def test_tts_and_moderation_are_explicit_not_implemented(self) -> None:
        runtime = _runtime(_config(model_type=ModelType.TTS))
        with pytest.raises(NotImplementedError, match="ADR-8"):
            runtime.invoke_tts()
        with pytest.raises(NotImplementedError, match="ADR-8"):
            runtime.get_tts_model_voices()
        with pytest.raises(NotImplementedError, match="ADR-8"):
            runtime.invoke_moderation()

    def test_structured_output_is_not_implemented(self) -> None:
        runtime = _runtime()
        with pytest.raises(NotImplementedError):
            runtime.invoke_llm_with_structured_output()

    @pytest.mark.parametrize(
        ("model_type", "probe_call"),
        [
            (ModelType.LLM, "completion"),
            (ModelType.TEXT_EMBEDDING, "embedding"),
            (ModelType.RERANK, "rerank"),
        ],
    )
    def test_validate_credentials_probes_minimal_call(
        self, monkeypatch: pytest.MonkeyPatch, model_type: ModelType, probe_call: str
    ) -> None:
        runtime = _runtime(_config(model_type=model_type))
        sentinel = {
            "completion": SimpleNamespace(
                choices=[SimpleNamespace(message={"content": "", "role": "assistant"})],
                usage=None,
                system_fingerprint=None,
            ),
            "embedding": SimpleNamespace(data=[{"embedding": [0.1]}], usage={"prompt_tokens": 1, "total_tokens": 1}),
            "rerank": SimpleNamespace(results=[]),
        }
        calls: list[str] = []
        for name, payload in sentinel.items():
            monkeypatch.setattr(litellm, name, lambda _n=name, _p=payload, **kwargs: calls.append(_n) or _p)

        runtime.validate_model_credentials(provider="openai", model_type=model_type, model="m", credentials={})

        assert calls == [probe_call]

    def test_validate_credentials_rejects_unprobable_types(self) -> None:
        for model_type in (ModelType.SPEECH2TEXT, ModelType.TTS, ModelType.MODERATION):
            runtime = _runtime(_config(model_type=model_type))
            with pytest.raises(ValueError, match="does not support endpoint probing"):
                runtime.validate_model_credentials(provider="openai", model_type=model_type, model="m", credentials={})

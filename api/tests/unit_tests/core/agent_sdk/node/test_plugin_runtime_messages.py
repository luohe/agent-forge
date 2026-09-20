from __future__ import annotations

import asyncio
import json
import threading
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from core.agent_sdk.node.model_proxy.adapters.plugin_runtime import (
    PluginRuntimeInvocationResolver,
    PluginRuntimeMessagesAdapter,
)
from core.agent_sdk.node.model_proxy.contracts import (
    PluginInvocation,
    ProviderCredential,
    RuntimeModel,
    RuntimePhysicalIdentity,
)
from core.agent_sdk.node.model_proxy.errors import (
    ModelCapabilityError,
    ProviderFailureError,
    ProviderTimeoutError,
    ProviderUnsupportedError,
)
from core.agent_sdk.node.model_proxy.use_case import SendModelMessage
from core.plugin.impl.exc import PluginDaemonInternalServerError, PluginNotFoundError
from graphon.model_runtime.entities.common_entities import I18nObject
from graphon.model_runtime.entities.llm_entities import LLMResult, LLMResultChunk, LLMResultChunkDelta, LLMUsage
from graphon.model_runtime.entities.message_entities import AssistantPromptMessage
from graphon.model_runtime.entities.model_entities import ModelFeature, ModelType
from graphon.model_runtime.entities.provider_entities import (
    ConfigurateMethod,
    CredentialFormSchema,
    FieldModelSchema,
    FormType,
    ModelCredentialSchema,
    ProviderCredentialSchema,
    ProviderEntity,
)
from models.agent_app_instance import RuntimeRole
from models.enums import PermissionEnum
from models.provider import ProviderCredential as ProviderCredentialRecord
from models.provider import ProviderModelCredential


def _runtime(provider: str = "acme/models/chat", **overrides) -> RuntimeModel:
    values = {
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "agent_id": "agent-1",
        "runtime_role": RuntimeRole.PREVIEW,
        "instance_id": "instance-1",
        "generation": 1,
        "snapshot_id": "snapshot-1",
        "snapshot_fingerprint": "fingerprint",
        "provider": provider,
        "model": "acme-chat",
        "credential_type": "provider",
        "credential_ref": "credential-1",
        "plugin_id": "acme/models",
    }
    values.update(overrides)
    return RuntimeModel(**values)


def _usage(prompt: int = 3, completion: int = 2) -> LLMUsage:
    return LLMUsage(
        prompt_tokens=prompt,
        prompt_unit_price=Decimal(0),
        prompt_price_unit=Decimal(0),
        prompt_price=Decimal(0),
        completion_tokens=completion,
        completion_unit_price=Decimal(0),
        completion_price_unit=Decimal(0),
        completion_price=Decimal(0),
        total_tokens=prompt + completion,
        total_price=Decimal(0),
        currency="USD",
        latency=0,
    )


class FakePluginRuntime:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def invoke_llm(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_plugin_resolver_uses_snapshot_credential_ref_and_schema_secrets(monkeypatch) -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ProviderCredentialRecord.__table__.create(engine)
    ProviderModelCredential.__table__.create(engine)
    with Session(engine) as session:
        old = ProviderCredentialRecord(
            tenant_id="tenant-1",
            provider_name="acme/models/chat",
            credential_name="old",
            encrypted_config=json.dumps({"token": "encrypted-old", "region": "cn"}),
            user_id=None,
            visibility=PermissionEnum.ALL_TEAM,
        )
        current = ProviderCredentialRecord(
            tenant_id="tenant-1",
            provider_name="acme/models/chat",
            credential_name="current",
            encrypted_config=json.dumps({"token": "encrypted-current", "region": "us"}),
            user_id=None,
            visibility=PermissionEnum.ALL_TEAM,
        )
        session.add_all([old, current])
        session.commit()
        old_ref = old.id

    @contextmanager
    def session_factory():
        with Session(engine) as session:
            yield session

    label = I18nObject(en_US="Token", zh_Hans="Token")
    provider = ProviderEntity(
        provider="acme/models/chat",
        label=label,
        supported_model_types=[ModelType.LLM],
        configurate_methods=[ConfigurateMethod.CUSTOMIZABLE_MODEL],
        provider_credential_schema=ProviderCredentialSchema(
            credential_form_schemas=[
                CredentialFormSchema(variable="token", label=label, type=FormType.SECRET_INPUT),
                CredentialFormSchema(variable="region", label=label, type=FormType.TEXT_INPUT),
            ]
        ),
    )
    model_schema = SimpleNamespace(model_type=ModelType.LLM, features=[ModelFeature.TOOL_CALL])
    assembly = SimpleNamespace(
        model_provider_factory=SimpleNamespace(get_provider_schema=lambda **_: provider),
        model_runtime=SimpleNamespace(get_model_schema=lambda **_: model_schema),
    )
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.plugin_runtime.encrypter.decrypt_token",
        lambda tenant_id, token: f"clear:{tenant_id}:{token}",
    )

    async def run():
        invocation = await PluginRuntimeInvocationResolver(
            session_factory=session_factory, assembly_factory=lambda **_: assembly
        ).resolve(_runtime(credential_ref=old_ref))
        assert invocation.credentials == {"token": "clear:tenant-1:encrypted-old", "region": "cn"}

    asyncio.run(run())
    engine.dispose()


def test_plugin_resolver_uses_exact_model_credential_and_model_schema_secrets(monkeypatch) -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ProviderCredentialRecord.__table__.create(engine)
    ProviderModelCredential.__table__.create(engine)
    with Session(engine) as session:
        credential = ProviderModelCredential(
            tenant_id="tenant-1",
            provider_name="acme/models/chat",
            model_name="acme-chat",
            model_type=ModelType.LLM,
            credential_name="snapshot",
            encrypted_config=json.dumps({"token": "encrypted-model", "region": "eu"}),
        )
        session.add(credential)
        session.commit()
        credential_ref = credential.id

    @contextmanager
    def session_factory():
        with Session(engine) as session:
            yield session

    label = I18nObject(en_US="Token", zh_Hans="Token")
    provider = ProviderEntity(
        provider="acme/models/chat",
        label=label,
        supported_model_types=[ModelType.LLM],
        configurate_methods=[ConfigurateMethod.CUSTOMIZABLE_MODEL],
        model_credential_schema=ModelCredentialSchema(
            model=FieldModelSchema(label=label),
            credential_form_schemas=[
                CredentialFormSchema(variable="token", label=label, type=FormType.SECRET_INPUT),
                CredentialFormSchema(variable="region", label=label, type=FormType.TEXT_INPUT),
            ],
        ),
    )
    model_schema = SimpleNamespace(model_type=ModelType.LLM, features=[])
    assembly = SimpleNamespace(
        model_provider_factory=SimpleNamespace(get_provider_schema=lambda **_: provider),
        model_runtime=SimpleNamespace(get_model_schema=lambda **_: model_schema),
    )
    monkeypatch.setattr(
        "core.agent_sdk.node.model_proxy.adapters.plugin_runtime.encrypter.decrypt_token",
        lambda tenant_id, token: f"clear:{tenant_id}:{token}",
    )

    async def run():
        invocation = await PluginRuntimeInvocationResolver(
            session_factory=session_factory, assembly_factory=lambda **_: assembly
        ).resolve(_runtime(credential_type="model", credential_ref=credential_ref))
        assert invocation.credentials == {"token": "clear:tenant-1:encrypted-model", "region": "eu"}

    asyncio.run(run())
    engine.dispose()


def test_plugin_resolver_maps_unavailable_provider_to_unsupported() -> None:
    assembly = SimpleNamespace(
        model_provider_factory=SimpleNamespace(
            get_provider_schema=lambda **_: (_ for _ in ()).throw(ValueError("invalid provider"))
        )
    )

    async def run():
        resolver = PluginRuntimeInvocationResolver(
            session_factory=lambda: pytest.fail("credentials must not be queried"),
            assembly_factory=lambda **_: assembly,
        )
        with pytest.raises(ProviderUnsupportedError) as exc_info:
            await resolver.resolve(_runtime())
        assert exc_info.value.code == "model_provider_unsupported"
        assert exc_info.value.status == 422

    asyncio.run(run())


def test_plugin_resolver_maps_unavailable_schema_to_unsupported() -> None:
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    ProviderCredentialRecord.__table__.create(engine)
    with Session(engine) as session:
        credential = ProviderCredentialRecord(
            tenant_id="tenant-1",
            provider_name="acme/models/chat",
            credential_name="current",
            encrypted_config="{}",
            user_id=None,
            visibility=PermissionEnum.ALL_TEAM,
        )
        session.add(credential)
        session.commit()
        credential_ref = credential.id

    @contextmanager
    def session_factory():
        with Session(engine) as session:
            yield session

    provider = SimpleNamespace(
        provider="acme/models/chat",
        provider_credential_schema=None,
        model_credential_schema=None,
    )
    assembly = SimpleNamespace(
        model_provider_factory=SimpleNamespace(get_provider_schema=lambda **_: provider),
        model_runtime=SimpleNamespace(get_model_schema=lambda **_: None),
    )

    async def run():
        resolver = PluginRuntimeInvocationResolver(
            session_factory=session_factory,
            assembly_factory=lambda **_: assembly,
        )
        with pytest.raises(ProviderUnsupportedError) as exc_info:
            await resolver.resolve(_runtime(credential_ref=credential_ref))
        assert exc_info.value.code == "model_provider_unsupported"
        assert exc_info.value.status == 422

    asyncio.run(run())
    engine.dispose()


@pytest.mark.parametrize(
    ("error", "expected", "expected_code"),
    [
        (PluginDaemonInternalServerError("daemon unavailable"), ProviderFailureError, "model_provider_failure"),
        (PluginNotFoundError("provider missing"), ProviderUnsupportedError, "model_provider_unsupported"),
    ],
)
def test_plugin_resolver_keeps_daemon_infrastructure_failure_distinct(
    error: Exception, expected: type[Exception], expected_code: str
) -> None:
    assembly = SimpleNamespace(
        model_provider_factory=SimpleNamespace(
            get_provider_schema=lambda **_: (_ for _ in ()).throw(error)
        )
    )

    async def run():
        resolver = PluginRuntimeInvocationResolver(
            session_factory=lambda: pytest.fail("credentials must not be queried"),
            assembly_factory=lambda **_: assembly,
        )
        with pytest.raises(expected) as exc_info:
            await resolver.resolve(_runtime())
        assert exc_info.value.code == expected_code

    asyncio.run(run())


def test_plugin_adapter_converts_non_stream_text_tool_and_usage() -> None:
    call = AssistantPromptMessage.ToolCall(
        id="call-1",
        type="function",
        function=AssistantPromptMessage.ToolCall.ToolCallFunction(name="weather", arguments='{"city":"Beijing"}'),
    )
    plugin = FakePluginRuntime(
        LLMResult(
            id="result-1",
            model="ignored",
            message=AssistantPromptMessage(content="checking", tool_calls=[call]),
            usage=_usage(),
        )
    )

    async def run():
        response = await PluginRuntimeMessagesAdapter().messages(
            runtime=_runtime(),
            invocation=PluginInvocation(plugin, {"secret": "trusted"}, frozenset({ModelFeature.TOOL_CALL})),
            payload={
                "model": "attacker-model",
                "messages": [{"role": "user", "content": "weather?"}],
                "max_tokens": 50,
                "tools": [{"name": "weather", "description": "lookup", "input_schema": {"type": "object"}}],
            },
        )
        body = await response.json_body()
        assert body["model"] == "acme-chat"
        assert body["stop_reason"] == "tool_use"
        assert body["content"] == [
            {"type": "text", "text": "checking"},
            {"type": "tool_use", "id": "call-1", "name": "weather", "input": {"city": "Beijing"}},
        ]
        assert body["usage"] == {"input_tokens": 3, "output_tokens": 2}

    asyncio.run(run())
    assert plugin.kwargs["provider"] == "acme/models/chat"
    assert plugin.kwargs["model"] == "acme-chat"
    assert plugin.kwargs["credentials"] == {"secret": "trusted"}
    assert plugin.kwargs["request_metadata"] == {"app_id": "app-1"}


def test_plugin_adapter_converts_streaming_text_tool_usage_and_finish_reason() -> None:
    tool_call = AssistantPromptMessage.ToolCall(
        id="call-2",
        type="function",
        function=AssistantPromptMessage.ToolCall.ToolCallFunction(name="search", arguments='{"q":"x"}'),
    )

    def chunks():
        yield LLMResultChunk(
            model="acme-chat",
            delta=LLMResultChunkDelta(index=0, message=AssistantPromptMessage(content="hello")),
        )
        yield LLMResultChunk(
            model="acme-chat",
            delta=LLMResultChunkDelta(
                index=0,
                message=AssistantPromptMessage(content="", tool_calls=[tool_call]),
                usage=_usage(5, 4),
                finish_reason="tool_calls",
            ),
        )

    async def run():
        response = await PluginRuntimeMessagesAdapter().messages(
            runtime=_runtime(),
            invocation=PluginInvocation(
                FakePluginRuntime(chunks()),
                {"secret": "trusted"},
                frozenset({ModelFeature.TOOL_CALL, ModelFeature.STREAM_TOOL_CALL}),
            ),
            payload={
                "messages": [{"role": "user", "content": "go"}],
                "max_tokens": 10,
                "stream": True,
                "tools": [{"name": "search", "input_schema": {}}],
            },
        )
        events = b"".join([event async for event in response.iter_sse()]).decode()
        assert '"type":"text_delta","text":"hello"' in events
        assert events.count('"type":"tool_use","id":"call-2","name":"search","input":{}') == 1
        assert events.count('"type":"input_json_delta","partial_json":"{\\"q\\":\\"x\\"}"') == 1
        assert '"stop_reason":"tool_use"' in events
        assert '"usage":{"output_tokens":4}' in events
        assert '"input_tokens":5' not in events
        assert events.endswith('event: message_stop\ndata: {"type":"message_stop"}\n\n')

    asyncio.run(run())


def test_plugin_adapter_deduplicates_repeated_complete_tool_chunks() -> None:
    tool_call = AssistantPromptMessage.ToolCall(
        id="call-repeat",
        type="function",
        function=AssistantPromptMessage.ToolCall.ToolCallFunction(name="search", arguments='{"q":"same"}'),
    )

    def chunks():
        for finish_reason in (None, "tool_calls"):
            yield LLMResultChunk(
                model="acme-chat",
                delta=LLMResultChunkDelta(
                    index=0,
                    message=AssistantPromptMessage(content="", tool_calls=[tool_call]),
                    finish_reason=finish_reason,
                ),
            )

    async def run():
        response = await PluginRuntimeMessagesAdapter().messages(
            runtime=_runtime(),
            invocation=PluginInvocation(
                FakePluginRuntime(chunks()),
                {},
                frozenset({ModelFeature.TOOL_CALL, ModelFeature.STREAM_TOOL_CALL}),
            ),
            payload={
                "messages": [],
                "max_tokens": 1,
                "stream": True,
                "tools": [{"name": "search", "input_schema": {}}],
            },
        )
        events = b"".join([event async for event in response.iter_sse()]).decode()
        assert events.count('"type":"tool_use","id":"call-repeat"') == 1
        assert events.count('"partial_json":"{\\"q\\":\\"same\\"}"') == 1

    asyncio.run(run())


def test_plugin_adapter_rejects_unsupported_thinking_and_forced_tool_choice() -> None:
    async def run():
        adapter = PluginRuntimeMessagesAdapter()
        invocation = PluginInvocation(FakePluginRuntime(None), {}, frozenset({ModelFeature.TOOL_CALL}))
        with pytest.raises(ModelCapabilityError, match="thinking"):
            await adapter.messages(
                runtime=_runtime(),
                invocation=invocation,
                payload={"messages": [], "max_tokens": 1, "thinking": {"type": "enabled", "budget_tokens": 10}},
            )
        disabled = await adapter.messages(
            runtime=_runtime(),
            invocation=PluginInvocation(
                FakePluginRuntime(
                    LLMResult(
                        id="disabled", model="ignored", message=AssistantPromptMessage(content="ok"), usage=_usage()
                    )
                ),
                {},
                frozenset(),
            ),
            payload={"messages": [], "max_tokens": 1, "thinking": {"type": "disabled"}},
        )
        assert (await disabled.json_body())["content"] == [{"type": "text", "text": "ok"}]
        with pytest.raises(ModelCapabilityError, match="automatic tool choice"):
            await adapter.messages(
                runtime=_runtime(),
                invocation=invocation,
                payload={
                    "messages": [],
                    "max_tokens": 1,
                    "tools": [{"name": "search"}],
                    "tool_choice": {"type": "tool", "name": "search"},
                },
            )
        await adapter.close()

    asyncio.run(run())


def test_plugin_adapter_accepts_equivalent_auto_tool_choice() -> None:
    plugin = FakePluginRuntime(
        LLMResult(
            id="result-auto",
            model="ignored",
            message=AssistantPromptMessage(content="ok"),
            usage=_usage(),
        )
    )

    async def run():
        response = await PluginRuntimeMessagesAdapter().messages(
            runtime=_runtime(),
            invocation=PluginInvocation(plugin, {}, frozenset({ModelFeature.TOOL_CALL})),
            payload={
                "messages": [],
                "max_tokens": 1,
                "tools": [{"name": "search", "input_schema": {}}],
                "tool_choice": {"type": "auto", "disable_parallel_tool_use": False},
            },
        )
        assert (await response.json_body())["content"] == [{"type": "text", "text": "ok"}]

    asyncio.run(run())


def test_plugin_adapter_rejects_hosted_tools_before_invoke() -> None:
    plugin = FakePluginRuntime(AssertionError("must not invoke"))

    async def run():
        with pytest.raises(ModelCapabilityError, match="client tools only"):
            await PluginRuntimeMessagesAdapter().messages(
                runtime=_runtime(),
                invocation=PluginInvocation(plugin, {}, frozenset({ModelFeature.TOOL_CALL})),
                payload={
                    "messages": [],
                    "max_tokens": 1,
                    "tools": [{"type": "web_search_20250305", "name": "web_search"}],
                },
            )

    asyncio.run(run())
    assert plugin.kwargs is None


def test_plugin_adapter_rejects_missing_tool_capability_before_invoke() -> None:
    plugin = FakePluginRuntime(AssertionError("must not invoke"))

    async def run():
        with pytest.raises(ModelCapabilityError):
            await PluginRuntimeMessagesAdapter().messages(
                runtime=_runtime(),
                invocation=PluginInvocation(plugin, {}, frozenset()),
                payload={"messages": [], "max_tokens": 1, "tools": [{"name": "x"}]},
            )

    asyncio.run(run())
    assert plugin.kwargs is None


def test_plugin_adapter_maps_plugin_errors() -> None:
    async def run():
        with pytest.raises(ProviderFailureError):
            await PluginRuntimeMessagesAdapter().messages(
                runtime=_runtime(),
                invocation=PluginInvocation(FakePluginRuntime(ValueError("boom")), {}, frozenset()),
                payload={"messages": [], "max_tokens": 1},
            )

    asyncio.run(run())


def test_plugin_adapter_times_out_invoke_and_releases_semaphore() -> None:
    unblock = threading.Event()

    class BlockingPluginRuntime:
        def invoke_llm(self, **_kwargs):
            unblock.wait(timeout=1)

    async def run():
        adapter = PluginRuntimeMessagesAdapter(max_concurrency=1, first_response_timeout_seconds=0.01)
        try:
            with pytest.raises(ProviderTimeoutError) as exc_info:
                await adapter.messages(
                    runtime=_runtime(),
                    invocation=PluginInvocation(BlockingPluginRuntime(), {}, frozenset()),
                    payload={"messages": [], "max_tokens": 1, "stream": True},
                )
            assert exc_info.value.code == "model_provider_timeout"
            await asyncio.wait_for(adapter._semaphore.acquire(), timeout=0.1)
            adapter._semaphore.release()
        finally:
            unblock.set()
            await adapter.close()

    asyncio.run(run())


def test_plugin_adapter_cancellation_releases_semaphore() -> None:
    started = threading.Event()
    unblock = threading.Event()

    class BlockingPluginRuntime:
        def invoke_llm(self, **_kwargs):
            started.set()
            unblock.wait(timeout=1)

    async def run():
        adapter = PluginRuntimeMessagesAdapter(max_concurrency=1, first_response_timeout_seconds=1)
        task = asyncio.create_task(
            adapter.messages(
                runtime=_runtime(),
                invocation=PluginInvocation(BlockingPluginRuntime(), {}, frozenset()),
                payload={"messages": [], "max_tokens": 1, "stream": True},
            )
        )
        try:
            await asyncio.to_thread(started.wait, 1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await asyncio.wait_for(adapter._semaphore.acquire(), timeout=0.1)
            adapter._semaphore.release()
        finally:
            unblock.set()
            await adapter.close()

    asyncio.run(run())


def test_use_case_selects_plugin_fallback_only_for_unknown_provider() -> None:
    calls: list[str] = []

    class Identity:
        async def resolve(self, _source_ip):
            return RuntimePhysicalIdentity("node", "app-1", RuntimeRole.PREVIEW, "instance-1", 1)

    class RuntimeResolver:
        def __init__(self, runtime):
            self.runtime = runtime

        async def resolve(self, _identity):
            return self.runtime

    class Credentials:
        async def resolve(self, _runtime):
            calls.append("credentials")
            return ProviderCredential("secret")

    class LiteLLM:
        async def messages(self, **_kwargs):
            calls.append("litellm")
            return SimpleNamespace()

    class PluginResolver:
        async def resolve(self, _runtime):
            calls.append("plugin-resolver")
            return PluginInvocation(FakePluginRuntime(None), {}, frozenset())

    class PluginAdapter:
        async def messages(self, **_kwargs):
            calls.append("plugin")
            return SimpleNamespace()

    async def run():
        unknown = SendModelMessage(
            identity_resolver=Identity(),
            model_resolver=RuntimeResolver(_runtime()),
            credential_repository=Credentials(),
            adapter=LiteLLM(),
            plugin_invocation_resolver=PluginResolver(),
            plugin_adapter=PluginAdapter(),
        )
        await unknown.execute(source_ip="127.0.0.1", payload={})
        assert calls == ["plugin-resolver", "plugin"]
        calls.clear()

        known = SendModelMessage(
            identity_resolver=Identity(),
            model_resolver=RuntimeResolver(_runtime("langgenius/openai/openai")),
            credential_repository=Credentials(),
            adapter=LiteLLM(),
            plugin_invocation_resolver=PluginResolver(),
            plugin_adapter=PluginAdapter(),
        )
        await known.execute(source_ip="127.0.0.1", payload={})
        assert calls == ["credentials", "litellm"]

    asyncio.run(run())

"""Contract tests for the ClaudeAgentSdkRuntime adapter (Task 5).

These exercise the only module allowed to touch ``claude_agent_sdk``:

- ``build_options`` produces a ``ClaudeAgentOptions`` opening all tools with the
  right setting sources, partial streaming, and the workspace ``cwd``.
- ``SdkMessageTranslator`` maps real SDK message objects (``StreamEvent`` /
  ``AssistantMessage`` / ``UserMessage`` / ``ResultMessage``) to the neutral
  ``SdkMessage`` union the SessionActor consumes — crucially *without* emitting a
  duplicate ``message`` for text already streamed as partial deltas.
- ``ClaudeAgentSdkRuntime`` / its session drive a fake ``ClaudeSDKClient`` so
  ``open``/``send``/``messages``/``interrupt``/``disconnect`` are asserted with no
  real subprocess, network, or sleep.

Real SDK types are constructed directly (they are plain dataclasses), so the
mapping is verified against the actual runtime shapes, not hand-rolled fakes.
"""

from __future__ import annotations

import asyncio
import dataclasses

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultError,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
)
from claude_agent_sdk._internal.sdk_mcp_bridge import SdkMcpBridge

from core.agent_sdk.adapters import claude_agent_sdk_runtime as car
from core.agent_sdk.adapters.claude_agent_sdk_runtime import (
    WORKSPACE_CWD,
    ClaudeAgentSdkRuntime,
    RuntimeLaunchRequest,
    SdkMessageTranslator,
    build_options,
)
from core.agent_sdk.application.contracts import RuntimeAttachment, RuntimeUserInput
from core.agent_sdk.application.runner.sdk_runtime_port import (
    SdkResult,
    SdkTextDelta,
    SdkThinkingDelta,
    SdkToolEvent,
)

# --- SDK object builders (real dataclasses) ---------------------------------


def test_progress_relay_is_bounded_and_keeps_freshest_ticks() -> None:
    relay = car._ProgressRelay()
    for written in range(100):
        relay.emit("tool-1", written, 100)
    assert relay.queue.qsize() == 64
    events = []
    while not relay.queue.empty():
        events.append(relay.queue.get_nowait())
    assert events[0].payload["bytes_written"] == 36
    assert events[-1].payload["bytes_written"] == 99


def _partial_text(text: str, *, uuid: str = "se-1", session_id: str = "sdk-1") -> StreamEvent:
    """A StreamEvent carrying one Anthropic ``content_block_delta`` text_delta."""
    return StreamEvent(
        uuid=uuid,
        session_id=session_id,
        event={"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
    )


def _assistant_text(
    text: str, *, session_id: str = "sdk-1", message_id: str = "msg-A", parent_tool_use_id: str | None = None
) -> AssistantMessage:
    return AssistantMessage(
        content=[TextBlock(text=text)],
        model="opus",
        session_id=session_id,
        uuid="am-1",
        message_id=message_id,
        parent_tool_use_id=parent_tool_use_id,
    )


def _assistant_tool_use(
    tool_use_id: str,
    name: str = "Read",
    *,
    session_id: str = "sdk-1",
    message_id: str = "msg-A",
    parent_tool_use_id: str | None = None,
) -> AssistantMessage:
    return AssistantMessage(
        content=[ToolUseBlock(id=tool_use_id, name=name, input={"file_path": "/x"})],
        model="opus",
        session_id=session_id,
        uuid="am-2",
        message_id=message_id,
        parent_tool_use_id=parent_tool_use_id,
    )


def _user_tool_result(
    tool_use_id: str,
    *,
    session_id: str = "sdk-1",
    parent_tool_use_id: str | None = None,
    tool_use_result: dict[str, object] | None = None,
) -> UserMessage:
    return UserMessage(
        content=[ToolResultBlock(tool_use_id=tool_use_id, content="ok")],
        uuid="um-1",
        parent_tool_use_id=parent_tool_use_id,
        tool_use_result=tool_use_result,
    )


def _success_result(text: str = "done", *, session_id: str = "sdk-1", origin_kind: str | None = None) -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id=session_id,
        result=text,
        usage={"input_tokens": 3, "output_tokens": 5},
        stop_reason="end_turn",
        terminal_reason="completed",
        uuid="rm-1",
        origin={"kind": origin_kind} if origin_kind is not None else None,
    )


def _aborted_result(*, session_id: str = "sdk-1", terminal_reason: str = "aborted_streaming") -> ResultMessage:
    return ResultMessage(
        subtype="success",
        duration_ms=1,
        duration_api_ms=1,
        is_error=False,
        num_turns=1,
        session_id=session_id,
        result=None,
        terminal_reason=terminal_reason,
        uuid="rm-2",
    )


def _failed_result(*, session_id: str = "sdk-1") -> ResultMessage:
    return ResultMessage(
        subtype="error_during_execution",
        duration_ms=1,
        duration_api_ms=1,
        is_error=True,
        num_turns=1,
        session_id=session_id,
        result="request failed",
        errors=["upstream unavailable"],
        api_error_status=503,
        terminal_reason="error",
        uuid="rm-3",
    )


# --- build_options -----------------------------------------------------------


def test_build_options_opens_default_tools_and_settings() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1"))
    # Visible whitelist tools plus the always-on todo Task* set.
    assert {"Read", "Write", "Edit", "Grep", "Glob", "Bash", "WebSearch", "WebFetch", "Agent"} <= set(o.tools)
    assert {"TaskCreate", "TaskUpdate", "TaskGet", "TaskList"} <= set(o.tools)
    assert o.setting_sources == ["project", "local", "user"]
    assert o.include_partial_messages is True
    assert str(o.cwd).endswith("/app-data/workspace")
    assert o.cwd == WORKSPACE_CWD


def test_build_options_sets_session_id_and_no_session_store() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="sess-uuid"))
    assert o.session_id == "sess-uuid"
    # resume relies on local claude/ transcripts, not an external mirror.
    assert o.session_store is None
    assert o.permission_mode == "bypassPermissions"


def test_build_options_injects_claude_config_dir_and_model() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", model="claude-opus-4-5"))
    assert o.env["CLAUDE_CONFIG_DIR"].endswith("/app-data/claude")
    assert o.env["CLAUDE_CODE_MAX_RETRIES"] == "2"
    assert o.model == "claude-opus-4-5"


def test_build_options_defaults_keep_default_tool_set_and_bypass() -> None:
    # With no per-agent config the container keeps its bypass default while
    # retaining a stable auto-approve subset that supports later live switching.
    o = build_options(RuntimeLaunchRequest(session_id="s1"))
    expected_tools = (
        set(car.DEFAULT_TOOLS)
        | set(car._ALWAYS_ON_TOOLS)
        | {
            "Monitor",
            "TaskOutput",
            "TaskStop",
            "ExitPlanMode",
        }
    )
    assert set(o.tools) == expected_tools
    assert set(o.allowed_tools) == expected_tools - set(car._DANGEROUS_TOOLS)
    # MCP resource tools remain disabled; HITL tools are now launchable.
    assert not ({"ListMcpResourcesTool", "ReadMcpResourceTool"} & set(o.tools))
    assert {"AskUserQuestion", "EnterPlanMode", "ExitPlanMode"} <= set(o.tools)
    assert o.permission_mode == "bypassPermissions"
    assert o.extra_args == {"allow-dangerously-skip-permissions": None}
    assert o.system_prompt is None
    assert o.max_turns is None


def test_build_options_accepts_dont_ask_launch_mode() -> None:
    options = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="dontAsk"))
    assert options.permission_mode == "dontAsk"


def test_build_options_honors_explicit_auto_approved_tools() -> None:
    options = build_options(
        RuntimeLaunchRequest(
            session_id="s1",
            allowed_tools=["Read", "Bash", "Write"],
            auto_approved_tools=["Read", "Bash"],
        )
    )
    assert "Bash" in options.allowed_tools
    assert "Read" in options.allowed_tools
    assert "Write" not in options.allowed_tools
    assert "TaskCreate" in options.allowed_tools


def test_build_options_empty_auto_approved_tools_drops_visible_tools() -> None:
    options = build_options(
        RuntimeLaunchRequest(
            session_id="s1",
            allowed_tools=["Read", "Bash"],
            auto_approved_tools=[],
        )
    )
    assert "Read" not in options.allowed_tools
    assert "Bash" not in options.allowed_tools
    assert "TaskCreate" in options.allowed_tools


def test_build_options_rejects_non_product_permission_mode() -> None:
    with pytest.raises(ValueError, match="unsupported permission mode"):
        build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="unknown"))  # type: ignore[arg-type]


def test_build_options_appends_agent_system_prompt_as_preset() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", system_prompt_append="You are a payroll expert."))
    # Append-style (决策 1): keep the claude_code preset base, append the persona.
    assert o.system_prompt == {"type": "preset", "preset": "claude_code", "append": "You are a payroll expert."}


def test_build_options_applies_agent_tool_whitelist() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Read", "Grep"]))
    # The whitelist narrows the visible set, but the always-on todo Task* tools
    # are still injected so the agent keeps its todo tracking.
    assert set(o.allowed_tools) == {"Read", "Grep"} | set(car._ALWAYS_ON_TOOLS)
    assert set(o.tools) == {"Read", "Grep"} | set(car._ALWAYS_ON_TOOLS)


def test_build_options_registers_dify_tools_with_single_mcp_prefix() -> None:
    # Regression: the SDK's create_sdk_mcp_server("dify_tools") namespaces each
    # tool under ``mcp__dify_tools__<bare-name>`` itself, so the @tool name must
    # stay bare. Over-prefixing produced ``mcp__dify_tools__mcp__dify_tools__<name>``
    # which no allow entry (single prefix) could match, blocking invocation.
    async def _invoker(_desc: dict, _args: dict, **_kwargs: object) -> dict:
        return {"content": [{"type": "text", "text": "ok"}]}

    o = build_options(
        RuntimeLaunchRequest(
            session_id="s1",
            dify_tools=[{"name": "parse", "description": "parse text", "json_schema": {}}],
            dify_tool_invoker=_invoker,
        )
    )
    # The SDK namespaces each tool under ``mcp__dify_tools__`` from the server
    # name alone, so the registered @tool names must stay bare.
    built = car._build_dify_sdk_tools(
        [{"name": "parse", "description": "parse text", "json_schema": {}}],
        _invoker,
    )
    registered_names = [t.name for t in built]
    assert registered_names == ["parse"]
    assert "mcp__dify_tools__parse" in o.allowed_tools
    assert "mcp__dify_tools__mcp__dify_tools__parse" not in o.allowed_tools


def test_dify_tool_persists_large_result_before_returning_to_sdk(tmp_path) -> None:
    import json

    async def run() -> None:
        large_text = json.dumps({"rows": ["中文日志" * 20000]})
        observed_by_invoker = {"called": False}

        async def invoker(_desc: dict, _args: dict, *_args_extra: object, **_kwargs: object) -> dict:
            observed_by_invoker["called"] = True
            return {"content": [{"type": "text", "text": large_text}]}

        store = car.ToolResultArtifactStore(tmp_path, session_id="platform-session")
        tools = car._build_dify_sdk_tools(
            [{"name": "query", "description": "query", "json_schema": {}}],
            invoker,
            session_id="platform-session",
            artifact_store=store,
        )

        result = await tools[0].handler({})

        assert observed_by_invoker["called"] is True
        assert len(json.dumps(result, ensure_ascii=False).encode("utf-8")) < 32 * 1024
        metadata = json.loads(result["content"][0]["text"])
        assert (tmp_path / metadata["workspace_path"]).read_text(encoding="utf-8") == large_text

    asyncio.run(run())


def test_dify_tool_resolves_conversation_key_without_replacing_actor_session_id() -> None:
    async def run() -> None:
        seen: list[tuple[str | None, str | None]] = []
        identity = car._DifySessionIdentity("platform-session")

        async def invoker(
            _desc: dict,
            _args: dict,
            session_id: str | None = None,
            *,
            conversation_key: str | None = None,
            **_kwargs: object,
        ) -> dict:
            seen.append((session_id, conversation_key))
            return {"content": [{"type": "text", "text": "ok"}]}

        tools = car._build_dify_sdk_tools(
            [{"name": "parse", "description": "parse", "json_schema": {}}],
            invoker,
            session_id="platform-session",
            conversation_key_provider=identity.current,
        )
        await tools[0].handler({})
        identity.update("browser-key-a")
        await tools[0].handler({})
        identity.update(None)
        await tools[0].handler({})

        assert seen == [
            ("platform-session", "platform-session"),
            ("platform-session", "browser-key-a"),
            ("platform-session", "platform-session"),
        ]

    asyncio.run(run())


def test_dify_tool_reads_tool_use_id_from_each_mcp_request() -> None:
    asyncio.run(_assert_dify_tool_reads_tool_use_id_from_each_mcp_request())


async def _assert_dify_tool_reads_tool_use_id_from_each_mcp_request() -> None:
    received: list[str | None] = []
    both_started = asyncio.Event()
    release = asyncio.Event()

    async def _invoker(_desc: dict, _args: dict, *, tool_use_id: str | None = None, **_kwargs: object) -> dict:
        received.append(tool_use_id)
        if len(received) == 2:
            both_started.set()
        await release.wait()
        return {"content": [{"type": "text", "text": "ok"}]}

    config = create_sdk_mcp_server("dify_tools")
    server = config["instance"]
    tools = car._build_dify_sdk_tools(
        [{"name": "parse", "description": "parse", "input_schema": {"type": "object", "properties": {}}}],
        _invoker,
        request_context=lambda: server.request_context,
    )
    # create_sdk_mcp_server registers all tools through one dispatcher; install
    # that dispatcher on the same Server whose request_context handlers read.
    registered = create_sdk_mcp_server("dify_tools", tools=tools)["instance"]
    server.request_handlers = registered.request_handlers
    bridge = SdkMcpBridge("dify_tools", server)
    try:
        initialized = await bridge.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            }
        )
        assert "result" in initialized
        await bridge.handle({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        def call(request_id: int, tool_use_id: str) -> dict:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "tools/call",
                "params": {
                    "name": "parse",
                    "arguments": {},
                    "_meta": {"claudecode/toolUseId": tool_use_id},
                },
            }

        first = asyncio.create_task(bridge.handle(call(2, "toolu-first")))
        second = asyncio.create_task(bridge.handle(call(3, "toolu-second")))
        try:
            await asyncio.wait_for(both_started.wait(), timeout=2)
        except TimeoutError:
            release.set()
            responses = await asyncio.gather(first, second)
            raise AssertionError(f"invocations={received!r}, responses={responses!r}")
        release.set()
        responses = await asyncio.gather(first, second)
        assert all("error" not in response for response in responses)
        assert sorted(received) == ["toolu-first", "toolu-second"]
    finally:
        release.set()
        await bridge.aclose()


def test_build_options_injects_always_on_tools_for_any_whitelist() -> None:
    # Even a single-tool whitelist that names none of the todo tools launches
    # with the full always-on set appended.
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Read"]))
    assert {"TaskCreate", "TaskUpdate", "TaskGet", "TaskList"} <= set(o.allowed_tools)


def test_build_options_expands_bash_background_dependencies() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Bash", "Read"]))
    # Bash stays visible and drags in background-task management tools, but its
    # dangerous call is not statically auto-approved.
    assert set(o.tools) == {"Bash", "Read", "Monitor", "TaskOutput", "TaskStop"} | set(car._ALWAYS_ON_TOOLS)
    assert set(o.allowed_tools) == set(o.tools) - {"Bash"}


def test_build_options_expands_agent_background_dependencies() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Agent"]))
    assert set(o.tools) == {"Agent", "Monitor", "TaskOutput", "TaskStop"} | set(car._ALWAYS_ON_TOOLS)
    assert set(o.allowed_tools) == set(o.tools) - {"Agent"}


def test_build_options_does_not_expand_without_shell_or_subagent() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Read", "WebFetch"]))
    # No background deps are pulled in; WebFetch stays visible but gated.
    assert set(o.tools) == {"Read", "WebFetch"} | set(car._ALWAYS_ON_TOOLS)
    assert set(o.allowed_tools) == {"Read"} | set(car._ALWAYS_ON_TOOLS)


def test_build_options_filters_disabled_tools_from_explicit_whitelist() -> None:
    # MCP resource discovery remains disabled even if submitted explicitly.
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Read", "ReadMcpResourceTool"]))
    assert set(o.allowed_tools) == {"Read"} | set(car._ALWAYS_ON_TOOLS)


def test_build_options_expands_plan_mode_with_silent_enter_and_gated_exit() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["AskUserQuestion", "EnterPlanMode"]))
    assert {"AskUserQuestion", "EnterPlanMode", "ExitPlanMode"} <= set(o.tools)
    assert "EnterPlanMode" in o.allowed_tools
    assert not ({"AskUserQuestion", "ExitPlanMode"} & set(o.allowed_tools))


def test_build_options_does_not_expand_legacy_exit_plan_mode() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["ExitPlanMode"]))
    assert "EnterPlanMode" not in o.tools
    assert "ExitPlanMode" in o.tools


def test_build_options_expansion_is_deduplicated_and_order_preserving() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", allowed_tools=["Bash", "Agent", "Monitor"]))
    # Monitor is both a dependency and explicitly listed: appears once, and the
    # explicit order (Bash, Agent, Monitor) precedes the pulled-in deps, which
    # precede the always-on todo tools appended last.
    assert o.tools == [
        "Bash",
        "Agent",
        "Monitor",
        "TaskOutput",
        "TaskStop",
        "TaskCreate",
        "TaskUpdate",
        "TaskGet",
        "TaskList",
    ]


def test_build_options_applies_turn_and_effort_caps() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", max_turns=50, effort="medium"))
    assert o.max_turns == 50
    assert o.effort == "medium"


def test_build_options_turn_cap_defaults_to_none_when_unset() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1"))
    assert o.max_turns is None
    assert o.effort is None


# --- translator: partial text is not duplicated by the complete AssistantMessage


def test_partial_text_not_duplicated() -> None:
    t = SdkMessageTranslator()
    out: list[object] = []
    out += t.translate(_partial_text("hello"))
    out += t.translate(_assistant_text("hello"))
    out += t.translate(_success_result("hello"))
    deltas = [m.text for m in out if isinstance(m, SdkTextDelta)]
    assert deltas == ["hello"]  # only the partial delta, the AssistantMessage text is dropped


def test_complete_text_falls_back_once_when_no_partial() -> None:
    t = SdkMessageTranslator()
    out: list[object] = []
    out += t.translate(_assistant_text("full answer"))  # no partial arrived this run
    out += t.translate(_success_result("full answer"))
    deltas = [m.text for m in out if isinstance(m, SdkTextDelta)]
    assert deltas == ["full answer"]  # degraded once


def test_partial_delta_maps_to_text_delta_with_uuid_and_session() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_partial_text("hi", uuid="se-9", session_id="sdk-42"))
    assert len(out) == 1
    msg = out[0]
    assert isinstance(msg, SdkTextDelta)
    assert msg.text == "hi"
    assert msg.uuid == "se-9"
    assert msg.sdk_session_id == "sdk-42"


def test_thinking_delta_is_forwarded_and_signature_delta_is_dropped() -> None:
    translator = SdkMessageTranslator()
    start = StreamEvent(
        uuid="se-1",
        session_id="sdk-1",
        event={"type": "message_start", "message": {"id": "msg-1"}},
    )
    thinking = StreamEvent(
        uuid="se-2",
        session_id="sdk-1",
        event={
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "plan"},
        },
    )
    signature = StreamEvent(
        uuid="se-3",
        session_id="sdk-1",
        event={
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "signature_delta", "signature": "secret"},
        },
    )
    translator.translate(start)
    out = translator.translate(thinking)
    assert translator.translate(signature) == []
    assert len(out) == 1
    assert isinstance(out[0], SdkThinkingDelta)
    assert out[0].text == "plan"
    assert out[0].message_id == "msg-1"


def test_complete_assistant_message_does_not_reemit_thinking() -> None:
    translator = SdkMessageTranslator()
    message = AssistantMessage(
        content=[ThinkingBlock(thinking="plan the edit", signature="secret"), TextBlock(text="done")],
        model="glm",
        session_id="sdk-1",
        uuid="am-9",
        message_id="msg-9",
    )
    out = translator.translate(message)
    assert not any(isinstance(item, SdkThinkingDelta) for item in out)
    assert [item.text for item in out if isinstance(item, SdkTextDelta)] == ["done"]


def test_tool_use_block_maps_to_tool_event() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_assistant_tool_use("tu-1", name="Read"))
    events = [m for m in out if isinstance(m, SdkToolEvent)]
    assert len(events) == 1
    assert events[0].kind == "tool_use"
    assert events[0].tool_use_id == "tu-1"
    assert events[0].name == "Read"


def test_tool_use_block_strips_dify_mcp_prefix() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_assistant_tool_use("tu-1", name="mcp__dify_tools__parse"))
    events = [m for m in out if isinstance(m, SdkToolEvent)]
    assert events[0].name == "parse"
    # Other MCP servers keep their namespace; only the Dify bridge is unprefixed.
    other = t.translate(_assistant_tool_use("tu-2", name="mcp__knowledge__search"))
    assert [m for m in other if isinstance(m, SdkToolEvent)][0].name == "mcp__knowledge__search"


def test_tool_result_block_maps_to_tool_event() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_user_tool_result("tu-1"))
    events = [m for m in out if isinstance(m, SdkToolEvent)]
    assert len(events) == 1
    assert events[0].kind == "tool_result"
    assert events[0].tool_use_id == "tu-1"


def test_single_edit_result_normalizes_camel_case_structured_patch() -> None:
    t = SdkMessageTranslator()
    t.translate(_assistant_tool_use("tu-1", name="Edit"))
    out = t.translate(
        _user_tool_result(
            "tu-1",
            tool_use_result={
                "structuredPatch": [
                    {
                        "oldStart": 79,
                        "oldLines": 2,
                        "newStart": 82,
                        "newLines": 2,
                        "lines": [" context", "-old", "+new"],
                    }
                ],
                "originalFile": "secret source must not cross the boundary",
            },
        )
    )

    event = next(m for m in out if isinstance(m, SdkToolEvent))
    assert event.payload == {
        "content": "ok",
        "structured_result": {
            "kind": "edit_patch",
            "version": 1,
            "file_path": "/x",
            "hunks": [
                {
                    "old_start": 79,
                    "old_lines": 2,
                    "new_start": 82,
                    "new_lines": 2,
                    "lines": [" context", "-old", "+new"],
                }
            ],
            "truncated": False,
        },
    }
    assert "originalFile" not in repr(event.payload)


def test_edit_patch_normalizer_accepts_snake_case_and_rejects_invalid_or_oversize() -> None:
    valid = {
        "structured_patch": [{"old_start": 1, "old_lines": 1, "new_start": 1, "new_lines": 1, "lines": ["-a", "+b"]}]
    }
    assert car._normalize_edit_tool_result(valid, {"file_path": "/x"}, succeeded=True) is not None
    assert car._normalize_edit_tool_result({"structuredPatch": "bad"}, {"file_path": "/x"}, succeeded=True) is None
    assert (
        car._normalize_edit_tool_result(
            {"structuredPatch": [{"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 1, "lines": ["-a", "+b"]}]},
            {"file_path": "/x"},
            succeeded=True,
        )
        is None
    )
    assert (
        car._normalize_edit_tool_result(
            {"structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1, "lines": ["a", "+b"]}]},
            {"file_path": "/x"},
            succeeded=True,
        )
        is None
    )
    assert (
        car._normalize_edit_tool_result(
            {
                "structuredPatch": [
                    {
                        "oldStart": 1,
                        "oldLines": 1,
                        "newStart": 1,
                        "newLines": 0,
                        "lines": [f"-{('x' * (car._EDIT_PATCH_MAX_LINE_BYTES + 1))}"],
                    }
                ]
            },
            {"file_path": "/x"},
            succeeded=True,
        )
        is None
    )


def test_edit_patch_rejects_unpaired_surrogates_in_path_and_lines() -> None:
    valid_patch = {
        "structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1, "lines": ["-a", "+b"]}]
    }
    surrogate_line_patch = {
        "structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 0, "lines": ["-\ud800"]}]
    }

    assert car._normalize_edit_tool_result(valid_patch, {"file_path": "/\ud800"}, succeeded=True) is None
    assert car._normalize_edit_tool_result(surrogate_line_patch, {"file_path": "/x"}, succeeded=True) is None


def test_edit_patch_rejects_unsafe_integer_and_final_serialized_oversize(monkeypatch) -> None:
    unsafe = {"structuredPatch": [{"oldStart": 10**3000, "oldLines": 1, "newStart": 1, "newLines": 0, "lines": ["-a"]}]}
    assert car._normalize_edit_tool_result(unsafe, {"file_path": "/x"}, succeeded=True) is None

    monkeypatch.setattr(car, "_EDIT_PATCH_MAX_BYTES", 150)
    structurally_small = {
        "structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1, "lines": ["-a", "+b"]}]
    }
    assert car._normalize_edit_tool_result(structurally_small, {"file_path": "/x"}, succeeded=True) is None


def test_realtime_duplicate_edit_tool_use_id_never_generates_artifact() -> None:
    translator = SdkMessageTranslator()
    translator.translate(_assistant_tool_use("tu-duplicate", name="Edit"))
    translator.translate(_assistant_tool_use("tu-duplicate", name="Edit"))

    events = translator.translate(
        _user_tool_result(
            "tu-duplicate",
            tool_use_result={
                "structuredPatch": [{"oldStart": 1, "oldLines": 1, "newStart": 1, "newLines": 1, "lines": ["-a", "+b"]}]
            },
        )
    )

    assert "structured_result" not in events[0].payload
    assert "tu-duplicate" in translator._ambiguous_edit_ids


def test_pending_edit_args_are_cleared_on_result_and_bounded() -> None:
    translator = SdkMessageTranslator()
    for index in range(car._PENDING_EDIT_ARGS_MAX + 1):
        translator.translate(_assistant_tool_use(f"tu-{index}", name="Edit"))
    assert translator._pending_edit_args == {}
    assert len(translator._seen_edit_ids) == car._PENDING_EDIT_ARGS_MAX
    assert translator._edit_tracking_saturated is True

    translator.translate(_success_result())
    assert translator._pending_edit_args == {}
    assert translator._seen_edit_ids == set()
    assert translator._ambiguous_edit_ids == set()
    assert translator._edit_tracking_saturated is False


def test_structured_result_is_not_duplicated_across_multiple_tool_results() -> None:
    t = SdkMessageTranslator()
    message = UserMessage(
        content=[
            ToolResultBlock(tool_use_id="tu-1", content="first"),
            ToolResultBlock(tool_use_id="tu-2", content="second"),
        ],
        tool_use_result={"task": {"id": "1", "subject": "Ambiguous"}},
    )

    events = [m for m in t.translate(message) if isinstance(m, SdkToolEvent)]
    assert len(events) == 2
    assert all("structured_result" not in event.payload for event in events)


def test_assistant_carries_message_id_for_delta_and_tool() -> None:
    """message_id (Anthropic message.id) rides on both text deltas and tool events
    so the front-end can merge partial+complete by message_id and group a turn."""
    t = SdkMessageTranslator()
    # A complete assistant text with no prior partial degrades to one delta.
    text_out = t.translate(_assistant_text("hi", message_id="msg-Z"))
    delta = next(m for m in text_out if isinstance(m, SdkTextDelta))
    assert delta.message_id == "msg-Z"

    tool_out = SdkMessageTranslator().translate(_assistant_tool_use("tu-1", message_id="msg-Y"))
    tool = next(m for m in tool_out if isinstance(m, SdkToolEvent))
    assert tool.message_id == "msg-Y"


def test_parent_tool_use_id_carried_for_subagent_attribution() -> None:
    """A subagent's messages carry parent_tool_use_id (pointing at the parent
    Task/Agent tool_use id); main-agent messages carry None."""
    t = SdkMessageTranslator()
    # main agent: parent None
    main = t.translate(_assistant_text("main", message_id="msg-M", parent_tool_use_id=None))
    assert next(m for m in main if isinstance(m, SdkTextDelta)).parent_tool_use_id is None

    # subagent text (complete block, no partial) -> delta with parent set
    sub = SdkMessageTranslator().translate(_assistant_text("sub", message_id="msg-S", parent_tool_use_id="tu-parent"))
    assert next(m for m in sub if isinstance(m, SdkTextDelta)).parent_tool_use_id == "tu-parent"

    # subagent tool_use
    sub_tool = SdkMessageTranslator().translate(
        _assistant_tool_use("tu-c", message_id="msg-S2", parent_tool_use_id="tu-parent")
    )
    assert next(m for m in sub_tool if isinstance(m, SdkToolEvent)).parent_tool_use_id == "tu-parent"

    # subagent tool_result (on UserMessage)
    sub_res = SdkMessageTranslator().translate(_user_tool_result("tu-c", parent_tool_use_id="tu-parent"))
    assert next(m for m in sub_res if isinstance(m, SdkToolEvent)).parent_tool_use_id == "tu-parent"


def test_success_result_maps_to_success_sdk_result() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_success_result("done"))
    results = [m for m in out if isinstance(m, SdkResult)]
    assert len(results) == 1
    assert results[0].status == "success"
    assert results[0].result_text == "done"
    assert results[0].metadata.get("model_usage") is not None or "usage" in results[0].metadata


def test_result_carries_origin_kind_and_still_resets_partial_tracking() -> None:
    t = SdkMessageTranslator()
    t.translate(_partial_text("autonomous"))

    result = t.translate(_success_result("done", origin_kind="task-notification"))[0]
    assert isinstance(result, SdkResult)
    assert result.origin_kind == "task-notification"

    next_turn = t.translate(_assistant_text("human reply"))
    assert [message.text for message in next_turn if isinstance(message, SdkTextDelta)] == ["human reply"]


def test_aborted_result_maps_to_aborted_sdk_result() -> None:
    t = SdkMessageTranslator()
    for reason in ("aborted_streaming", "aborted_tools"):
        out = SdkMessageTranslator().translate(_aborted_result(terminal_reason=reason))
        results = [m for m in out if isinstance(m, SdkResult)]
        assert len(results) == 1
        assert results[0].status == "aborted"


def test_failed_result_maps_to_failed_sdk_result() -> None:
    result = SdkMessageTranslator().translate(_failed_result())[0]

    assert isinstance(result, SdkResult)
    assert result.status == "failed"
    assert result.result_text == "request failed"
    assert result.metadata == {
        "subtype": "error_during_execution",
        "terminal_reason": "error",
        "api_error_status": 503,
        "errors": ["upstream unavailable"],
    }


def test_result_resets_partial_tracking_between_runs() -> None:
    t = SdkMessageTranslator()
    # run 1: partial arrives, so the complete text is dropped
    t.translate(_partial_text("a"))
    t.translate(_success_result("a"))
    # run 2: no partial this time -> complete text must degrade once again
    out: list[object] = []
    out += t.translate(_assistant_text("b"))
    out += t.translate(_success_result("b"))
    deltas = [m.text for m in out if isinstance(m, SdkTextDelta)]
    assert deltas == ["b"]


def test_unknown_message_type_is_ignored_without_crashing() -> None:
    t = SdkMessageTranslator()

    class Weird:
        pass

    assert t.translate(Weird()) == []


def test_system_message_is_passed_through_as_notice() -> None:
    """Full passthrough: a SystemMessage (init/task_*/etc.) is no longer dropped —
    it becomes a neutral SdkSystemNotice carrying its subtype and data so the
    front-end can render/route it (rendering choice is UX, not filtering)."""
    from claude_agent_sdk import SystemMessage

    from core.agent_sdk.application.runner.sdk_runtime_port import SdkSystemNotice

    t = SdkMessageTranslator()
    out = t.translate(SystemMessage(subtype="init", data={"model": "opus", "cwd": "/app-data/workspace"}))
    notices = [m for m in out if isinstance(m, SdkSystemNotice)]
    assert len(notices) == 1
    assert notices[0].system_type == "init"
    assert notices[0].data["model"] == "opus"


# --- runtime session behaviour (fake ClaudeSDKClient) ------------------------


class FakeClaudeSDKClient:
    """Minimal stand-in for ClaudeSDKClient used to drive the adapter session."""

    def __init__(self) -> None:
        self.connect_calls = 0
        self.query_calls: list[str] = []
        self.interrupt_calls = 0
        self.disconnect_calls = 0
        self.permission_mode_calls: list[str] = []
        self.model_calls: list[str | None] = []
        self._inbox: asyncio.Queue[object] = asyncio.Queue()
        self._end = object()

    async def connect(self, prompt: object | None = None) -> None:
        self.connect_calls += 1

    async def query(self, prompt: str, session_id: str = "default") -> None:
        self.query_calls.append(prompt)

    async def receive_messages(self):
        while True:
            item = await self._inbox.get()
            if item is self._end:
                return
            if isinstance(item, BaseException):
                raise item
            yield item

    async def interrupt(self) -> None:
        self.interrupt_calls += 1

    async def set_permission_mode(self, mode: str) -> None:
        self.permission_mode_calls.append(mode)

    async def set_model(self, model: str | None = None) -> None:
        self.model_calls.append(model)

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

    # test hooks
    async def feed(self, message: object) -> None:
        await self._inbox.put(message)

    async def stop_stream(self) -> None:
        await self._inbox.put(self._end)


def _runtime_session_with_sdk_id() -> tuple[car._ClaudeRuntimeSession, FakeClaudeSDKClient]:
    fake = FakeClaudeSDKClient()
    session = car._ClaudeRuntimeSession(fake, directory=WORKSPACE_CWD, sdk_session_id="sdk-1")
    return session, fake


def test_open_connects_and_send_queries() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))
        assert fake.connect_calls == 1

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))
        assert len(fake.query_calls) == 1
        assert isinstance(fake.query_calls[0], car._RawUserMessage)

        await session.interrupt()
        assert fake.interrupt_calls == 1

        await session.disconnect()
        assert fake.disconnect_calls == 1

    asyncio.run(run())


def test_send_updates_dify_identity_without_changing_claude_session_id() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        options = build_options(RuntimeLaunchRequest(session_id="platform-session"))
        session, _knowledge = await runtime.open("platform-session", options)
        identity = options._agentforge_dify_session_identity

        await session.send(RuntimeUserInput(client_message_id="message-1", text="first", session_key="browser-key-a"))
        assert identity.current() == "browser-key-a"
        await session.send(RuntimeUserInput(client_message_id="message-2", text="second"))
        assert identity.current() == "platform-session"
        assert options.session_id == "platform-session"
        assert options.resume is None
        await session.disconnect()

    asyncio.run(run())


def test_abort_kills_cli_cancels_tool_and_waits_for_process_exit() -> None:
    class FakeProcess:
        pid = 424242

        def __init__(self) -> None:
            self.returncode: int | None = None
            self.kill_calls = 0
            self.exited = asyncio.Event()

        def kill(self) -> None:
            self.kill_calls += 1
            # A signal is not process-exit confirmation.
            assert self.returncode is None

        async def wait(self) -> int:
            await self.exited.wait()
            assert self.returncode is not None
            return self.returncode

        def finish_exit(self) -> None:
            self.returncode = -9
            self.exited.set()

    async def run() -> None:
        process = FakeProcess()
        fake = FakeClaudeSDKClient()
        fake._transport = type("FakeTransport", (), {"_process": process})()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        options = build_options(RuntimeLaunchRequest(session_id="platform-session"))
        session, _knowledge = await runtime.open("platform-session", options)
        invoker_started = asyncio.Event()
        invoker_cancelled = asyncio.Event()

        async def stalled_invoker(*_args: object, **_kwargs: object) -> dict:
            invoker_started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                invoker_cancelled.set()
                raise
            return {}

        tools = car._build_dify_sdk_tools(
            [{"name": "queryRawData", "description": "query", "json_schema": {}}],
            stalled_invoker,
            task_registry=options._agentforge_tool_tasks,
        )
        tool_task = asyncio.create_task(tools[0].handler({}))
        await invoker_started.wait()
        abort_task = asyncio.create_task(session.abort())
        await asyncio.wait_for(invoker_cancelled.wait(), timeout=0.1)
        for _ in range(100):
            if process.kill_calls:
                break
            await asyncio.sleep(0)
        assert process.kill_calls == 1
        assert abort_task.done() is False
        assert fake.disconnect_calls == 0

        process.finish_exit()
        await asyncio.wait_for(abort_task, timeout=0.1)
        await session.abort()
        assert process.kill_calls == 1
        await session.disconnect()
        assert fake.disconnect_calls == 1
        await asyncio.gather(tool_task, return_exceptions=True)

    asyncio.run(run())


def test_abort_kill_failure_still_cancels_tool_invoker() -> None:
    class FailingProcess:
        pid = 424242
        returncode = None

        def kill(self) -> None:
            raise PermissionError("cannot kill")

    async def run() -> None:
        fake = FakeClaudeSDKClient()
        fake._transport = type("FakeTransport", (), {"_process": FailingProcess()})()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        options = build_options(RuntimeLaunchRequest(session_id="platform-session"))
        session, _knowledge = await runtime.open("platform-session", options)
        invoker_started = asyncio.Event()
        invoker_cancelled = asyncio.Event()

        async def stalled_invoker(*_args: object, **_kwargs: object) -> dict:
            invoker_started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                invoker_cancelled.set()
                raise
            return {}

        tools = car._build_dify_sdk_tools(
            [{"name": "queryRawData", "description": "query", "json_schema": {}}],
            stalled_invoker,
            task_registry=options._agentforge_tool_tasks,
        )
        tool_task = asyncio.create_task(tools[0].handler({}))
        await invoker_started.wait()
        with pytest.raises(PermissionError, match="cannot kill"):
            await session.abort()
        await asyncio.wait_for(invoker_cancelled.wait(), timeout=0.1)
        await asyncio.gather(tool_task, return_exceptions=True)
        assert fake.disconnect_calls == 0

    asyncio.run(run())


@pytest.mark.skipif(car.os.name != "posix", reason="process groups are POSIX-only")
def test_abort_kills_cli_process_group(monkeypatch: pytest.MonkeyPatch) -> None:
    class ExitedProcess:
        pid = 424242
        returncode = -9

        async def wait(self) -> int:
            return -9

    signals = []

    def record_killpg(pgid: int, sig: int) -> None:
        signals.append((pgid, sig))

    monkeypatch.setattr(car.os, "killpg", record_killpg)

    async def run() -> None:
        fake = FakeClaudeSDKClient()
        transport = car._ProcessGroupCliTransport(
            prompt=car._empty_prompt_stream(),
            options=build_options(RuntimeLaunchRequest(session_id="platform-session")),
        )
        transport._process = ExitedProcess()
        fake._transport = transport
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open(
            "platform-session", build_options(RuntimeLaunchRequest(session_id="platform-session"))
        )
        await session.abort()
        assert signals == [(424242, car.signal.SIGKILL)]

    asyncio.run(run())


@pytest.mark.skipif(car.os.name != "posix", reason="process-group transport is POSIX-only")
def test_default_transport_preserves_permission_callback_and_wraps_cli() -> None:
    async def permission_callback(*_args: object) -> None:
        return None

    options = dataclasses.replace(
        build_options(RuntimeLaunchRequest(session_id="platform-session")),
        can_use_tool=permission_callback,
    )
    client = car._default_client_factory(options)
    transport = client._custom_transport
    assert isinstance(transport, car._ProcessGroupCliTransport)
    assert transport._options.permission_prompt_tool_name == "stdio"
    transport._cli_path = "/bin/echo"
    command = transport._build_command()
    assert command[:2] == [car.sys.executable, "-c"]
    assert command[2] == car._PROCESS_GROUP_LAUNCHER
    assert "/bin/echo" in command[3:]


@pytest.mark.parametrize("media_type", ["text/csv", "text/markdown"])
def test_session_send_normalizes_text_attachment_media_type_in_query_payload(monkeypatch, media_type: str) -> None:
    async def run() -> None:
        monkeypatch.setattr(car.Path, "read_bytes", lambda path: "名称,数量\n苹果,2".encode())
        attachment = RuntimeAttachment(
            upload_id="upload-text",
            relative_path="attachments/report.csv",
            original_name="原始报告.csv",
            kind="text",
            media_type=media_type,
            size=23,
            sha256="a" * 64,
        )
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        await session.send(RuntimeUserInput(client_message_id="message-1", attachments=[attachment]))

        [query] = fake.query_calls
        [payload] = [item async for item in query]
        assert payload == {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {
                        "type": "document",
                        "source": {"type": "text", "media_type": "text/plain", "data": "名称,数量\n苹果,2"},
                        "title": "原始报告.csv",
                    }
                ],
            },
        }
        assert attachment.media_type == media_type

    asyncio.run(run())


def test_session_send_preserves_pdf_and_image_wire_media_types(monkeypatch) -> None:
    file_contents = {"report.pdf": b"%PDF-1.7", "diagram.png": b"png-bytes"}

    async def run() -> None:
        monkeypatch.setattr(car.Path, "read_bytes", lambda path: file_contents[path.name])
        attachments = [
            RuntimeAttachment(
                upload_id="upload-pdf",
                relative_path="attachments/report.pdf",
                original_name="report.pdf",
                kind="pdf",
                media_type="application/pdf",
                size=8,
                sha256="b" * 64,
            ),
            RuntimeAttachment(
                upload_id="upload-image",
                relative_path="attachments/diagram.png",
                original_name="diagram.png",
                kind="image",
                media_type="image/png",
                size=9,
                sha256="c" * 64,
            ),
        ]
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        await session.send(RuntimeUserInput(client_message_id="message-1", attachments=attachments))

        [query] = fake.query_calls
        [payload] = [item async for item in query]
        assert payload["message"]["content"] == [
            {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0xLjc="},
                "title": "report.pdf",
            },
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/png", "data": "cG5nLWJ5dGVz"},
            },
        ]

    asyncio.run(run())


def test_session_send_rejects_non_utf8_text_attachment(monkeypatch) -> None:
    async def run() -> None:
        monkeypatch.setattr(car.Path, "read_bytes", lambda path: b"\xff")
        attachment = RuntimeAttachment(
            upload_id="upload-text",
            relative_path="attachments/note.txt",
            original_name="note.txt",
            kind="text",
            media_type="text/csv",
            size=1,
            sha256="d" * 64,
        )
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        with pytest.raises(UnicodeDecodeError):
            await session.send(RuntimeUserInput(client_message_id="message-1", attachments=[attachment]))
        assert fake.query_calls == []

    asyncio.run(run())


def test_user_uuid_correlation_retries_when_result_precedes_transcript_write(monkeypatch) -> None:
    async def run() -> None:
        snapshots = [[], [], [_hist_user_text("user-1", "hello")]]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0, 0.0))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))

        assert (await session.current_user_message()).id == "user-1"

    asyncio.run(run())


def test_user_uuid_correlation_assigns_batch_flush_in_fifo_order(monkeypatch) -> None:
    async def run() -> None:
        snapshots = [
            [],
            [],
            [_hist_user_text("user-1", "first"), _hist_user_text("user-2", "second")],
        ]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0,))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="first"))
        await session.send(RuntimeUserInput(client_message_id="message-2", text="second"))

        assert (await session.current_user_message()).id == "user-1"
        assert (await session.current_user_message()).id == "user-2"
        assert await session.current_user_message() is None

    asyncio.run(run())


def test_runtime_session_reads_authoritative_user_message_by_uuid(monkeypatch) -> None:
    async def run() -> None:
        message = _FakeSessionMessage(
            "user",
            "user-1",
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": "aGk="},
                    },
                    {"type": "text", "text": "hello"},
                ],
            },
        )
        snapshots = [[], [message]]
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))
        projected = await session.current_user_message()

        assert projected is not None
        assert projected.id == "user-1"
        assert projected.content == "hello"
        assert projected.attachments[0]["block_index"] == 0
        assert projected.attachments[0]["downloadable"] is True

    asyncio.run(run())


def test_user_uuid_correlation_does_not_reuse_consumed_uuid(monkeypatch) -> None:
    async def run() -> None:
        snapshots = [[], [_hist_user_text("user-1", "hello")]]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0,))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))

        assert (await session.current_user_message()).id == "user-1"
        assert await session.current_user_message() is None

    asyncio.run(run())


def test_user_message_correlation_timeout_degrades_without_shifting_or_growing(monkeypatch, caplog) -> None:
    async def run() -> None:
        snapshots = [[], [], [_hist_user_text("late-user", "first")]]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0,))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="sensitive body"))
        assert await session.current_user_message() is None
        await session.send(RuntimeUserInput(client_message_id="message-2", text="second"))

        assert await session.current_user_message() is None
        assert len(session._user_message_claims) == 0
        assert "session_id=sdk-1" in caplog.text
        assert "sensitive body" not in caplog.text

    asyncio.run(run())


def test_user_message_correlation_uses_history_projection_to_exclude_task_notification(monkeypatch) -> None:
    async def run() -> None:
        notification = _task_notification("task-1", "tu-bg", "completed")
        snapshots = [
            [_hist_assistant("a-1", "msg-A", [_tool_use_block("tu-bg", "Bash", {"command": "sleep 1"})])],
            [
                _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-bg", "Bash", {"command": "sleep 1"})]),
                _hist_user_text("notification", notification),
                _hist_user_text("user-1", "hello"),
            ],
        ]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0,))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))

        projected = await session.current_user_message()
        assert projected is not None
        assert projected.id == "user-1"

    asyncio.run(run())


def test_user_message_correlation_skips_cli_interrupt_marker(monkeypatch) -> None:
    """A Stop writes a synthetic user row (no promptSource) that must never steal a
    real message's claim — structurally, not by matching its text."""

    async def run() -> None:
        interrupt = _FakeSessionMessage(
            "user",
            "interrupt-1",
            {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]},
        )
        snapshots = [[], [interrupt, _hist_user_text("user-1", "hello")]]
        monkeypatch.setattr(car, "_USER_UUID_RETRY_DELAYS", (0.0,))
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: snapshots.pop(0))
        monkeypatch.setattr(
            car,
            "_read_user_prompt_sources",
            lambda session_id, directory=None: {"interrupt-1": True, "user-1": False},
        )
        session, _ = _runtime_session_with_sdk_id()

        await session.send(RuntimeUserInput(client_message_id="message-1", text="hello"))

        projected = await session.current_user_message()
        assert projected is not None
        assert projected.id == "user-1"
        assert projected.content == "hello"
        assert projected.synthetic is False

    asyncio.run(run())


def test_project_transcript_flags_cli_written_user_row_as_synthetic() -> None:
    """Provenance (promptSource absent) tags the interrupt row, not its text."""
    messages = [
        _hist_user_text("user-1", "real message"),
        _FakeSessionMessage(
            "user",
            "interrupt-1",
            {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]},
        ),
    ]
    rows = car._project_transcript(
        messages,
        user_prompt_sources={"user-1": False, "interrupt-1": True},
    )
    user_rows = [row for row in rows if row.get("role") == "user"]
    assert [row["id"] for row in user_rows] == ["user-1", "interrupt-1"]
    # A real client message carries no synthetic flag; the CLI row does.
    assert "synthetic" not in user_rows[0]
    assert user_rows[1]["synthetic"] is True
    assert user_rows[1]["content"] == "[Request interrupted by user for tool use]"


def test_project_transcript_inserts_absorbed_queued_prompt_after_owning_turn() -> None:
    """An absorbed mid-turn prompt projects as a user row right after the turn
    whose ``info`` holds its ``parent_uuid`` (the tool_result user entry)."""
    messages = [
        _hist_user_text("user-1", "第一个问题"),
        _hist_assistant("a-1", "msg-A", [_tool_use_block("tool-1", "WebSearch", {"query": "x"})]),
        _hist_tool_result("tool-result-uuid", "tool-1", "search hit"),
    ]
    rows = car._project_transcript(
        messages,
        queued_prompts=[{"uuid": "qp-1", "parent_uuid": "tool-result-uuid", "content": "marker: 82js7j3 停止"}],
    )
    ids = [row["id"] for row in rows]
    assert ids == ["user-1", "msg-A", "qp-1"]
    absorbed = rows[2]
    assert absorbed["role"] == "user"
    assert absorbed["content"] == "marker: 82js7j3 停止"


def test_project_transcript_appends_queued_prompt_at_tail_when_parent_unmatched() -> None:
    """An absorbed prompt whose ``parent_uuid`` matches no turn still surfaces —
    appended at the tail rather than dropped."""
    messages = [
        _hist_user_text("user-1", "hi"),
        _hist_assistant("a-1", "msg-A", [_text_block("answer")]),
    ]
    rows = car._project_transcript(
        messages,
        queued_prompts=[{"uuid": "qp-1", "parent_uuid": "missing-uuid", "content": "第二句"}],
    )
    assert [row["id"] for row in rows] == ["user-1", "msg-A", "qp-1"]
    assert rows[2]["role"] == "user"
    assert rows[2]["content"] == "第二句"


def test_read_transcript_queued_prompts_reads_prompt_attachments_only(monkeypatch, tmp_path) -> None:
    """Only ``attachment.type == queued_command`` with ``commandMode == prompt``
    is recovered; user rows, task-notifications, and empty prompts are skipped."""
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(
        '{"type":"user","uuid":"u-1","promptSource":"sdk"}\n'
        + '{"type":"attachment","uuid":"qp-1","parentUuid":"tool-result-uuid",'
        + '"attachment":{"type":"queued_command","commandMode":"prompt",'
        + '"prompt":[{"type":"text","text":"marker: 82js7j3 "},{"type":"text","text":"停止"}]}}\n'
        + '{"type":"attachment","uuid":"task-1","parentUuid":"x",'
        + '"attachment":{"type":"queued_command","commandMode":"task-notification","prompt":"bg done"}}\n'
        + '{"type":"attachment","uuid":"qp-2","parentUuid":"y",'
        + '"attachment":{"type":"queued_command","commandMode":"prompt","prompt":""}}\n'
        + '{"type":"attachment","uuid":"env-1","attachment":{"type":"environment"}}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    prompts = car._read_transcript_queued_prompts(session_id, "/workspace")

    assert prompts == [
        {"uuid": "qp-1", "parent_uuid": "tool-result-uuid", "content": "marker: 82js7j3 停止"},
    ]


def test_read_user_prompt_sources_flags_synthetic_only_when_both_fields_absent(monkeypatch, tmp_path) -> None:
    """AND hardening: a row is synthetic only when ``promptSource`` AND
    ``permissionMode`` are both absent — a single field's drift fails toward "not
    synthetic" so a real message is never wrongly hidden."""
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(
        '{"type":"user","uuid":"u-real","promptSource":"sdk","permissionMode":"auto"}\n'
        + '{"type":"user","uuid":"u-cli","promptSource":null,"permissionMode":null}\n'
        + '{"type":"user","uuid":"u-prompt-only-null","promptSource":null,"permissionMode":"auto"}\n'
        + '{"type":"user","uuid":"u-mode-only-null","promptSource":"sdk","permissionMode":null}\n'
        + '{"type":"assistant","uuid":"u-not-user","promptSource":null,"permissionMode":null}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    sources = car._read_user_prompt_sources(session_id, "/workspace")

    assert sources == {
        "u-real": False,
        "u-cli": True,
        "u-prompt-only-null": False,
        "u-mode-only-null": False,
    }


def test_session_messages_translate_sdk_stream_to_neutral() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        await fake.feed(_partial_text("Hel"))
        await fake.feed(_partial_text("lo"))
        await fake.feed(_assistant_text("Hello"))  # must not duplicate
        await fake.feed(_success_result("Hello"))
        await fake.stop_stream()

        collected = [m async for m in session.messages()]
        texts = [m.text for m in collected if isinstance(m, SdkTextDelta)]
        results = [m for m in collected if isinstance(m, SdkResult)]
        assert texts == ["Hel", "lo"]
        assert len(results) == 1
        assert results[0].status == "success"

    asyncio.run(run())


def test_session_messages_does_not_duplicate_terminal_when_result_error_follows_result() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))
        await fake.feed(_failed_result())
        await fake.feed(ResultError("request failed", data={"session_id": "sdk-1"}, exit_code=1))

        collected = [message async for message in session.messages()]

        assert len([message for message in collected if isinstance(message, SdkResult)]) == 1

    asyncio.run(run())


def test_session_messages_called_once_per_session() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        await fake.stop_stream()
        _ = [m async for m in session.messages()]
        # a second messages() call must not open a second SDK output reader
        raised = False
        try:
            session.messages()
        except RuntimeError:
            raised = True
        assert raised

    asyncio.run(run())


# --- open(): create-vs-resume resolution (Fix A) ----------------------------
#
# The platform session_id is passed to the CLI as ``--session-id`` (create) on
# first open. But the CLI transcript persists in the bind-mounted ``claude/``
# dir, while the in-memory SessionRegistry is cleared on Runner restart. So a
# second open of the *same* id (after restart / container rebuild) must resume,
# not re-create — re-creating an existing id fails with "already in use".
# ``open`` probes ``get_session_info`` and rewrites the options accordingly.


def test_open_creates_when_session_absent(monkeypatch) -> None:
    """Unknown session id -> pass session_id (create), leave resume unset."""

    async def run() -> None:
        monkeypatch.setattr(car, "get_session_info", lambda session_id, directory=None: None)
        seen: list[object] = []

        def factory(options):
            seen.append(options)
            return FakeClaudeSDKClient()

        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        await runtime.open("new-uuid", build_options(RuntimeLaunchRequest(session_id="new-uuid")))

        assert len(seen) == 1
        assert seen[0].session_id == "new-uuid"
        assert seen[0].resume is None

    asyncio.run(run())


def test_open_resumes_when_session_exists(monkeypatch) -> None:
    """Known session id -> resume it, drop session_id (avoid 'already in use')."""

    async def run() -> None:
        info = _FakeSessionInfo("old-uuid", "prior chat", 123)
        monkeypatch.setattr(car, "get_session_info", lambda session_id, directory=None: info)
        seen: list[object] = []

        def factory(options):
            seen.append(options)
            return FakeClaudeSDKClient()

        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        await runtime.open("old-uuid", build_options(RuntimeLaunchRequest(session_id="old-uuid")))

        assert len(seen) == 1
        assert seen[0].resume == "old-uuid"
        assert seen[0].session_id is None

    asyncio.run(run())


def test_open_probes_session_in_cwd_directory(monkeypatch) -> None:
    """The existence probe must look in the options' cwd (the SDK project dir)."""

    async def run() -> None:
        calls: list[tuple[str, object]] = []

        def fake_get_session_info(session_id, directory=None):
            calls.append((session_id, directory))

        monkeypatch.setattr(car, "get_session_info", fake_get_session_info)
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: FakeClaudeSDKClient())
        await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

        assert calls == [("s1", WORKSPACE_CWD)]

    asyncio.run(run())


# --- ClaudeSdkSessionReader projection (Task 6 dependency) -------------------


class _FakeSessionInfo:
    def __init__(self, session_id, summary, last_modified, custom_title=None):
        self.session_id = session_id
        self.summary = summary
        self.last_modified = last_modified
        self.custom_title = custom_title


class _FakeSessionMessage:
    def __init__(self, type, uuid, message):
        self.type = type
        self.uuid = uuid
        self.message = message


def test_session_reader_lists_and_projects_sessions(monkeypatch) -> None:
    async def run() -> None:
        infos = [
            _FakeSessionInfo("s-1", "summary A", 100, custom_title="Custom"),
            _FakeSessionInfo("s-2", "summary B", 200),
        ]
        monkeypatch.setattr(car, "list_sessions", lambda directory=None: infos)
        reader = car.ClaudeSdkSessionReader(directory="/app-data/workspace")
        rows = await reader.list_sessions()
        assert rows[0] == {"session_id": "s-1", "title": "Custom", "updated_at": 100}
        assert rows[1] == {"session_id": "s-2", "title": "summary B", "updated_at": 200}

    asyncio.run(run())


# --- history projection: raw-dict SessionMessage builders -------------------
#
# The reader consumes SDK ``SessionMessage`` objects whose ``.message`` is the
# raw Anthropic message dict (role/content/id, content = block dicts). These
# builders mirror that shape (unlike the real-object builders above, which the
# real-time translator path uses).


def _hist_user_text(uuid: str, text: str) -> _FakeSessionMessage:
    return _FakeSessionMessage("user", uuid, {"role": "user", "content": text})


def _hist_tool_result(uuid: str, tool_use_id: str, content, is_error=None) -> _FakeSessionMessage:
    block: dict = {"type": "tool_result", "tool_use_id": tool_use_id, "content": content}
    if is_error is not None:
        block["is_error"] = is_error
    return _FakeSessionMessage("user", uuid, {"role": "user", "content": [block]})


def _hist_assistant(uuid: str, message_id: str, blocks: list) -> _FakeSessionMessage:
    return _FakeSessionMessage("assistant", uuid, {"role": "assistant", "id": message_id, "content": blocks})


def _text_block(text: str) -> dict:
    return {"type": "text", "text": text}


def _thinking_block(text: str) -> dict:
    return {"type": "thinking", "thinking": text}


def _tool_use_block(tool_use_id: str, name: str, args: dict) -> dict:
    return {"type": "tool_use", "id": tool_use_id, "name": name, "input": args}


def _read_messages(monkeypatch, messages: list) -> list[dict]:
    async def run() -> list[dict]:
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: messages)
        reader = car.ClaudeSdkSessionReader(directory="/app-data/workspace")
        return await reader.get_session_messages("s-1")

    return asyncio.run(run())


def test_session_reader_projects_mixed_user_content_without_source_data(monkeypatch) -> None:
    rows = _read_messages(
        monkeypatch,
        [
            _FakeSessionMessage(
                "user",
                "550e8400-e29b-41d4-a716-446655440000",
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "分析"},
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/png", "data": "aGVsbG8="},
                        },
                        {"type": "text", "text": "这些文件"},
                        {
                            "type": "document",
                            "title": "../../report\r\n.pdf",
                            "source": {"type": "base64", "media_type": "application/pdf", "data": "cGRm"},
                        },
                        {
                            "type": "document",
                            "title": "notes.txt",
                            "source": {"type": "text", "media_type": "text/plain", "data": "你好"},
                        },
                    ],
                },
            )
        ],
    )

    assert rows == [
        {
            "id": "550e8400-e29b-41d4-a716-446655440000",
            "role": "user",
            "content": "分析这些文件",
            "info": [
                {
                    "type": "user",
                    "uuid": "550e8400-e29b-41d4-a716-446655440000",
                    "message": {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "分析"},
                            {"type": "image"},
                            {"type": "text", "text": "这些文件"},
                            {"type": "document", "title": "../../report\r\n.pdf"},
                            {"type": "document", "title": "notes.txt"},
                        ],
                    },
                }
            ],
            "attachments": [
                {
                    "block_index": 1,
                    "kind": "image",
                    "name": "550e8400-e29b-41d4-a716-446655440000-1.png",
                    "original_name": None,
                    "media_type": "image/png",
                    "size": 5,
                    "width": None,
                    "height": None,
                    "previewable": True,
                    "downloadable": True,
                },
                {
                    "block_index": 3,
                    "kind": "document",
                    "name": "report.pdf",
                    "original_name": "report.pdf",
                    "media_type": "application/pdf",
                    "size": 3,
                    "width": None,
                    "height": None,
                    "previewable": False,
                    "downloadable": True,
                },
                {
                    "block_index": 4,
                    "kind": "document",
                    "name": "notes.txt",
                    "original_name": "notes.txt",
                    "media_type": "text/plain",
                    "size": 6,
                    "width": None,
                    "height": None,
                    "previewable": False,
                    "downloadable": True,
                },
            ],
        }
    ]
    assert "data" not in repr(rows)


def test_session_reader_reads_attachment_by_exact_current_chain_uuid_and_block(monkeypatch) -> None:
    messages = [
        _FakeSessionMessage(
            "user",
            "u-current",
            {
                "content": [
                    {"type": "text", "text": "read"},
                    {
                        "type": "document",
                        "title": "../notes.txt",
                        "source": {"type": "text", "media_type": "text/plain", "data": "你好"},
                    },
                ]
            },
        )
    ]

    async def run():
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: messages)
        return await car.ClaudeSdkSessionReader().get_attachment_content("s-1", "u-current", 1)

    content = asyncio.run(run())
    assert content.content == "你好".encode()
    assert content.media_type == "text/plain"
    assert content.name == "notes.txt"
    assert content.previewable is False


def test_session_reader_rejects_wrong_uuid_index_and_invalid_base64(monkeypatch) -> None:
    messages = [
        _FakeSessionMessage(
            "user",
            "u-current",
            {
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/png", "data": "not base64"},
                    }
                ]
            },
        )
    ]

    async def read(message_uuid: str, block_index: int):
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: messages)
        return await car.ClaudeSdkSessionReader().get_attachment_content("s-1", message_uuid, block_index)

    import pytest

    with pytest.raises(car.AttachmentContentNotFoundError):
        asyncio.run(read("u-old", 0))
    with pytest.raises(car.AttachmentContentNotFoundError):
        asyncio.run(read("u-current", 1))
    with pytest.raises(car.AttachmentContentInvalidError):
        asyncio.run(read("u-current", 0))


def test_session_reader_projects_plain_text_turn(monkeypatch) -> None:
    """A user question + a text-only assistant reply project to two clean rows.

    The assistant row now carries ``run_id`` (= its ``message.id``) and an empty
    ``tool_events`` list; the user row keeps the minimal shape.
    """
    rows = _read_messages(
        monkeypatch,
        [
            _hist_user_text("u-1", "hi"),
            _hist_assistant("a-1", "msg-A", [_text_block("hello")]),
        ],
    )
    assert rows[0] == {
        "id": "u-1",
        "role": "user",
        "content": "hi",
        "info": [{"type": "user", "uuid": "u-1", "message": {"role": "user", "content": "hi"}}],
    }
    assert rows[1] == {
        "id": "msg-A",
        "role": "assistant",
        "content": "hello",
        "run_id": "msg-A",
        "tool_events": [],
        "info": [
            {
                "type": "assistant",
                "uuid": "a-1",
                "message": {"role": "assistant", "id": "msg-A", "content": [{"type": "text", "text": "hello"}]},
            }
        ],
    }


def test_session_reader_recovers_normalized_edit_patch_from_current_transcript(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(
        "not json\n"
        + '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"tu-edit","content":"ok"}]},'
        + '"toolUseResult":{"structuredPatch":[{"oldStart":79,"oldLines":1,"newStart":82,"newLines":1,'
        + '"lines":["-before","+after"]}],"originalFile":"private"}}\n',
        encoding="utf-8",
    )
    messages = [
        _hist_assistant(
            "a-1", "msg-A", [_tool_use_block("tu-edit", "Edit", {"file_path": "/workspace/a.ts", "replace_all": True})]
        ),
        _hist_tool_result("u-1", "tu-edit", "ok"),
    ]
    monkeypatch.setattr(car, "get_session_messages", lambda requested, directory=None: messages)
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    async def read():
        return await car.ClaudeSdkSessionReader(directory="/workspace").get_session_messages(session_id)

    rows = asyncio.run(read())
    artifact = rows[0]["tool_events"][0]["structured_result"]
    assert artifact["file_path"] == "/workspace/a.ts"
    assert artifact["hunks"][0]["old_start"] == 79
    assert artifact["hunks"][0]["new_start"] == 82
    assert "originalFile" not in repr(rows)


def test_session_reader_ignores_surrogate_patch_without_failing_history(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(
        '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"tu-edit"}]},'
        '"toolUseResult":{"structuredPatch":[{"oldStart":1,"oldLines":1,"newStart":1,"newLines":0,'
        '"lines":["-\\ud800"]}]}}\n',
        encoding="utf-8",
    )
    messages = [
        _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-edit", "Edit", {"file_path": "/workspace/a.ts"})]),
        _hist_tool_result("u-1", "tu-edit", "ok"),
    ]
    monkeypatch.setattr(car, "get_session_messages", lambda requested, directory=None: messages)
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    async def read():
        return await car.ClaudeSdkSessionReader(directory="/workspace").get_session_messages(session_id)

    rows = asyncio.run(read())
    assert rows[0]["tool_events"][0]["result"] == "ok"
    assert "structured_result" not in rows[0]["tool_events"][0]


def test_transcript_patch_reader_bounds_lines_bytes_and_candidates(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / "bounded.jsonl"
    oversized = b"{" + (b"x" * 1_000) + b"}\n"
    candidate = (
        b'{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"tu-ok"}]},'
        b'"toolUseResult":{"structuredPatch":[]}}\n'
    )
    transcript.write_bytes(oversized + candidate)
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)
    monkeypatch.setattr(car, "_TRANSCRIPT_MAX_LINE_BYTES", 256)
    monkeypatch.setattr(car, "_TRANSCRIPT_MAX_SCAN_BYTES", len(oversized) + len(candidate))

    assert car._read_transcript_tool_results(session_id, "/workspace") == {"tu-ok": {"structuredPatch": []}}

    monkeypatch.setattr(car, "_TRANSCRIPT_MAX_SCAN_BYTES", len(oversized))
    assert car._read_transcript_tool_results(session_id, "/workspace") == {}


def test_transcript_patch_reader_skips_bad_utf8_and_bad_json(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / "malformed.jsonl"
    transcript.write_bytes(b"\xff\xfe\nnot-json\n")
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    assert car._read_transcript_tool_results(session_id, "/workspace") == {}


def test_transcript_patch_reader_stops_before_parsing_line_after_candidate_budget(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / "candidates.jsonl"
    transcript.write_text(
        "".join(
            f'{{"type":"user","message":{{"content":[{{"type":"tool_result","tool_use_id":"tu-{index}"}}]}},'
            '"toolUseResult":{"structuredPatch":[]}}\n'
            for index in range(3)
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)
    monkeypatch.setattr(car, "_TRANSCRIPT_MAX_CANDIDATES", 2)
    real_loads = car.json.loads
    parse_calls = 0

    def bounded_loads(value):
        nonlocal parse_calls
        parse_calls += 1
        if parse_calls > 2:
            raise AssertionError("line after candidate budget must not be parsed")
        return real_loads(value)

    monkeypatch.setattr(car.json, "loads", bounded_loads)

    results = car._read_transcript_tool_results(session_id, "/workspace")
    assert list(results) == ["tu-0", "tu-1"]
    assert parse_calls == 2


def test_transcript_patch_reader_rejects_duplicate_tool_use_ids(monkeypatch, tmp_path) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"
    transcript = tmp_path / "duplicates.jsonl"
    candidate = (
        '{{"type":"user","message":{{"content":[{{"type":"tool_result","tool_use_id":"tu-duplicate"}}]}},'
        '"toolUseResult":{result}}}\n'
    )
    transcript.write_text(
        candidate.format(result='{"structuredPatch":[]}')
        + candidate.format(result='{"structuredPatch":[]}')
        + candidate.format(result='{"structuredPatch":[{"conflict":true}]}'),
        encoding="utf-8",
    )
    monkeypatch.setattr(car, "_resolve_session_file_path", lambda requested, directory=None: transcript)

    assert car._read_transcript_tool_results(session_id, "/workspace") == {}


def test_transcript_patch_reader_fails_closed_for_private_helper_runtime_error(monkeypatch) -> None:
    session_id = "550e8400-e29b-41d4-a716-446655440000"

    def fail(*args):
        raise RuntimeError("private SDK drift")

    monkeypatch.setattr(car, "_resolve_session_file_path", fail)
    assert car._read_transcript_tool_results(session_id, "/workspace") == {}


def test_transcript_patch_reader_rejects_path_like_session_id(monkeypatch) -> None:
    called = False

    def resolve(*args):
        nonlocal called
        called = True

    monkeypatch.setattr(car, "_resolve_session_file_path", resolve)
    assert car._read_transcript_tool_results("../../escape", "/workspace") == {}
    assert called is False


def test_session_reader_strips_dify_mcp_prefix_from_sent_tool_names(monkeypatch) -> None:
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant(
                "a-1",
                "msg-A",
                [_tool_use_block("tu-X", "mcp__dify_tools__parse", {"text": "hi"})],
            ),
        ],
    )
    assert rows[0]["tool_events"][0]["name"] == "parse"
    assert rows[0]["info"][0]["message"]["content"][0]["name"] == "parse"


def test_session_reader_pairs_single_tool_into_tool_events(monkeypatch) -> None:
    """A one-tool turn: tool_use (assistant) + tool_result (separate user msg)
    pair into one ``tool_events`` item on the assistant row; the final text
    answer is a distinct assistant row (different ``message.id``)."""
    rows = _read_messages(
        monkeypatch,
        [
            _hist_user_text("u-1", "读取文件"),
            _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-X", "Read", {"file_path": "/x"})]),
            _hist_tool_result("u-2", "tu-X", "hello auto dify"),  # is_error absent → None
            _hist_assistant("a-2", "msg-B", [_text_block("文件内容是 hello auto dify")]),
        ],
    )
    assert len(rows) == 3
    assert rows[0] == {
        "id": "u-1",
        "role": "user",
        "content": "读取文件",
        "info": [{"type": "user", "uuid": "u-1", "message": {"role": "user", "content": "读取文件"}}],
    }
    assert rows[1] == {
        "id": "msg-A",
        "role": "assistant",
        "content": "",
        "run_id": "msg-A",
        "tool_events": [
            {
                "tool_use_id": "tu-X",
                "name": "Read",
                "args": {"file_path": "/x"},
                "result": "hello auto dify",
                "is_error": False,
            }
        ],
        "info": [
            {
                "type": "assistant",
                "uuid": "a-1",
                "message": {
                    "role": "assistant",
                    "id": "msg-A",
                    "content": [{"type": "tool_use", "id": "tu-X", "name": "Read", "input": {"file_path": "/x"}}],
                },
            },
            {
                "type": "user",
                "uuid": "u-2",
                "message": {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tu-X", "content": "hello auto dify"}],
                },
            },
        ],
    }
    assert rows[2]["content"] == "文件内容是 hello auto dify"
    assert rows[2]["tool_events"] == []


def test_session_reader_groups_parallel_tools_sharing_message_id(monkeypatch) -> None:
    """Two tool_use blocks that share one ``message.id`` collapse into ONE
    assistant row even though a tool_result user message sits between them
    (non-adjacent fragments). Guards the message.id-keyed accumulation."""
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant("a-1", "msg-P", [_tool_use_block("tu-X", "Read", {"file_path": "/x"})]),
            _hist_tool_result("u-1", "tu-X", "content-x"),
            _hist_assistant("a-2", "msg-P", [_tool_use_block("tu-Y", "Bash", {"command": "ls"})]),
            _hist_tool_result("u-2", "tu-Y", "content-y", is_error=False),
            _hist_assistant("a-3", "msg-Q", [_text_block("完成")]),
        ],
    )
    assistant_rows = [r for r in rows if r["role"] == "assistant"]
    assert len(assistant_rows) == 2  # msg-P (2 tools) + msg-Q (text)
    grouped = assistant_rows[0]
    assert grouped["id"] == "msg-P"
    assert len(grouped["tool_events"]) == 2
    assert grouped["tool_events"][0] == {
        "tool_use_id": "tu-X",
        "name": "Read",
        "args": {"file_path": "/x"},
        "result": "content-x",
        "is_error": False,
    }
    assert grouped["tool_events"][1] == {
        "tool_use_id": "tu-Y",
        "name": "Bash",
        "args": {"command": "ls"},
        "result": "content-y",
        "is_error": False,
    }


def test_session_reader_marks_failed_tool(monkeypatch) -> None:
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-X", "Bash", {"command": "boom"})]),
            _hist_tool_result("u-1", "tu-X", "error output", is_error=True),
        ],
    )
    ev = rows[0]["tool_events"][0]
    assert ev["is_error"] is True
    assert ev["result"] == "error output"


def test_session_reader_keeps_unfinished_tool_without_result(monkeypatch) -> None:
    """A tool_use with no matching tool_result (in-progress turn) still yields a
    tool_event, but without a ``result`` key and with ``is_error`` False."""
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-X", "Read", {"file_path": "/x"})]),
        ],
    )
    ev = rows[0]["tool_events"][0]
    assert "result" not in ev
    assert ev["is_error"] is False


def _task_notification(task_id: str, tool_use_id: str, status: str, *, suffix: str = "") -> str:
    return (
        "<task-notification>\n"
        f"<task-id>{task_id}</task-id>\n"
        f"<tool-use-id>{tool_use_id}</tool-use-id>\n"
        f"<status>{status}</status>\n"
        "</task-notification>"
        f"{suffix}"
    )


def test_session_reader_hides_strict_matching_task_notification_and_keeps_reply(monkeypatch) -> None:
    """SessionMessage lacks origin; strict shape plus known tool id is the best-effort boundary."""
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-bg", "Bash", {"command": "sleep 1"})]),
            _hist_user_text("u-1", _task_notification("task-1", "tu-bg", "completed")),
            _hist_assistant("a-2", "msg-B", [_text_block("后续回复")]),
        ],
    )

    assert [row["role"] for row in rows] == ["assistant", "assistant"]
    assert rows[-1]["content"] == "后续回复"
    assert "result" not in rows[0]["tool_events"][0]
    assert rows[0]["info"][1]["message"]["content"] == _task_notification("task-1", "tu-bg", "completed")


def test_session_reader_preserves_task_notification_like_text(monkeypatch) -> None:
    contents = [
        _task_notification("task-1", "tu-unknown", "completed"),
        _task_notification("", "tu-bg", "completed"),
        _task_notification("task-1", "tu-bg", "running"),
        _task_notification("task-1", "tu-bg", "completed", suffix=" user text"),
        "请解释 <task-notification><task-id>task-1</task-id>"
        "<tool-use-id>tu-bg</tool-use-id><status>completed</status></task-notification>",
    ]
    rows = _read_messages(
        monkeypatch,
        [
            _hist_assistant("a-1", "msg-A", [_tool_use_block("tu-bg", "Bash", {"command": "sleep 1"})]),
            *[_hist_user_text(f"u-{index}", content) for index, content in enumerate(contents)],
        ],
    )
    assert [row["content"] for row in rows if row["role"] == "user"] == contents


def test_session_reader_passes_sdk_message_through_and_omits_missing_created_at(monkeypatch) -> None:
    """Unknown official message keys survive; display text stays the joined answer."""
    assistant = _hist_assistant(
        "a-1",
        "msg-A",
        [
            {"type": "thinking", "thinking": "secret reasoning", "signature": "sig-secret"},
            _text_block("visible answer"),
        ],
    )
    assistant.message["model"] = "claude-opus-4-8"
    assistant.message["usage"] = {"output_tokens": 12}
    assistant.message["stop_reason"] = "end_turn"
    assistant.message["vendor_extension"] = {"keep": True}
    rows = _read_messages(monkeypatch, [assistant])
    assert "created_at" not in rows[0]
    assert rows[0]["content"] == "visible answer"
    message = rows[0]["info"][0]["message"]
    assert message["model"] == "claude-opus-4-8"
    assert message["usage"] == {"output_tokens": 12}
    assert message["stop_reason"] == "end_turn"
    assert message["vendor_extension"] == {"keep": True}
    assert message["content"][0]["thinking"] == "secret reasoning"
    assert "signature" not in message["content"][0]


# --- HITL: interactive permission mode, tool split, can_use_tool binding ------


def test_build_options_interactive_mode_splits_dangerous_out_of_auto_approve() -> None:
    # Under an interactive mode the dangerous tools stay model-visible (tools) but
    # leave the SDK auto-approve subset (allowed_tools) so they fall through to
    # can_use_tool instead of being shadowed by a bare allow entry.
    o = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="default"))
    assert "Bash" in o.tools
    assert "Bash" not in o.allowed_tools
    assert "WebSearch" in o.tools
    assert "WebSearch" not in o.allowed_tools
    # Non-dangerous tools stay auto-approved; edits remain mode-controlled.
    assert "Read" in o.allowed_tools
    assert "Write" not in o.allowed_tools
    assert "Edit" not in o.allowed_tools
    assert o.permission_mode == "default"


def test_build_options_bypass_keeps_dangerous_tools_out_of_static_allow_rules() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="bypassPermissions"))
    assert "Bash" in o.tools
    assert "Bash" not in o.allowed_tools


def test_dynamic_tool_gate_denies_only_current_policy_tools() -> None:
    async def run() -> None:
        captured: dict[str, object] = {}

        def factory(options):
            captured["options"] = options
            return FakeClaudeSDKClient()

        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        options = build_options(RuntimeLaunchRequest(session_id="s1"))
        session, _knowledge = await runtime.open("s1", options)
        gate = captured["options"].hooks["PreToolUse"][0].hooks[0]

        assert await gate({"tool_name": "AskUserQuestion"}, None, None) == {}
        await session.set_disallowed_tools(frozenset({"AskUserQuestion"}))
        denied = await gate({"tool_name": "AskUserQuestion"}, None, None)
        assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert await gate({"tool_name": "Read"}, None, None) == {}
        await session.set_disallowed_tools(frozenset())
        assert await gate({"tool_name": "AskUserQuestion"}, None, None) == {}

    asyncio.run(run())


def test_build_options_keeps_callback_across_initial_modes() -> None:
    handler = object()
    for mode in ("default", "acceptEdits", "plan", "auto", "bypassPermissions"):
        options = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode=mode), can_use_tool=handler)
        assert options.can_use_tool is handler


def test_open_binds_permission_handler_under_interactive_mode() -> None:
    from claude_agent_sdk import ToolPermissionContext

    from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest

    async def run() -> None:
        captured: dict[str, object] = {}

        def factory(options):
            captured["can_use_tool"] = options.can_use_tool
            return FakeClaudeSDKClient()

        seen: list[InteractionRequest] = []

        async def handler(request: InteractionRequest) -> InteractionDecision:
            seen.append(request)
            return InteractionDecision(behavior="allow")

        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        options = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="default"))
        await runtime.open("s1", options, permission_handler=handler)

        bound = captured["can_use_tool"]
        assert bound is not None
        # Driving the bound SDK callback raises a neutral InteractionRequest and
        # maps the decision back to a PermissionResultAllow.
        result = await bound("Bash", {"command": "ls"}, ToolPermissionContext(tool_use_id="tu-1"))
        assert seen[0].tool_name == "Bash"
        assert seen[0].kind == "tool_permission"
        assert seen[0].tool_use_id == "tu-1"
        assert result.behavior == "allow"

    asyncio.run(run())


def test_open_binds_permission_handler_when_initial_mode_is_bypass() -> None:
    async def run() -> None:
        captured: dict[str, object] = {}

        def factory(options):
            captured["can_use_tool"] = options.can_use_tool
            captured["allowed_tools"] = options.allowed_tools
            return FakeClaudeSDKClient()

        async def handler(request):
            return car.InteractionDecision(behavior="allow")

        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        options = build_options(RuntimeLaunchRequest(session_id="s1", permission_mode="bypassPermissions"))
        session, _knowledge = await runtime.open("s1", options, permission_handler=handler)
        await session.set_permission_mode("default")

        assert captured["can_use_tool"] is not None
        assert "Bash" not in captured["allowed_tools"]

    asyncio.run(run())


def test_bound_callback_strips_dify_mcp_prefix_from_sent_tool_name() -> None:
    from claude_agent_sdk import ToolPermissionContext

    from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest

    async def run() -> None:
        seen: list[str] = []

        async def handler(request: InteractionRequest) -> InteractionDecision:
            seen.append(request.tool_name)
            return InteractionDecision(behavior="allow")

        bound = car._bind_can_use_tool(handler)
        await bound("mcp__dify_tools__parse", {"text": "hi"}, ToolPermissionContext(tool_use_id="tu-1"))
        await bound("Bash", {"command": "ls"}, ToolPermissionContext(tool_use_id="tu-2"))
        assert seen == ["parse", "Bash"]

    asyncio.run(run())


def test_bound_callback_maps_special_hitl_kinds_and_keeps_enter_plan_generic() -> None:
    from claude_agent_sdk import ToolPermissionContext

    from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest

    async def run() -> None:
        kinds: list[str] = []

        async def handler(request: InteractionRequest) -> InteractionDecision:
            kinds.append(request.kind)
            if request.kind == "ask_question":
                return InteractionDecision(behavior="allow", updated_input={**request.tool_input, "answers": {}})
            return InteractionDecision(behavior="allow")

        bound = car._bind_can_use_tool(handler)
        await bound("AskUserQuestion", {"questions": []}, ToolPermissionContext(tool_use_id="q-1"))
        await bound("EnterPlanMode", {}, ToolPermissionContext(tool_use_id="enter-1"))
        await bound("ExitPlanMode", {"plan": "do it"}, ToolPermissionContext(tool_use_id="exit-1"))
        assert kinds == ["ask_question", "tool_permission", "exit_plan"]

    asyncio.run(run())


def test_exit_plan_approval_updates_session_permission_mode() -> None:
    from claude_agent_sdk import ToolPermissionContext

    from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest

    async def run() -> None:
        async def handler(request: InteractionRequest) -> InteractionDecision:
            return InteractionDecision(behavior="allow", permission_mode="acceptEdits")

        bound = car._bind_can_use_tool(handler)
        result = await bound(
            "ExitPlanMode",
            {"plan": "do it"},
            ToolPermissionContext(tool_use_id="exit-1"),
        )
        assert result.behavior == "allow"
        assert result.updated_permissions == [
            car.PermissionUpdate(type="setMode", mode="acceptEdits", destination="session")
        ]

    asyncio.run(run())


def test_bound_callback_deny_maps_to_permission_result_deny() -> None:
    from claude_agent_sdk import ToolPermissionContext

    from core.agent_sdk.application.runner.sdk_runtime_port import InteractionDecision, InteractionRequest

    async def run() -> None:
        async def handler(request: InteractionRequest) -> InteractionDecision:
            return InteractionDecision(behavior="deny", message="nope", interrupt=True)

        bound = car._bind_can_use_tool(handler)
        result = await bound("Bash", {"command": "rm -rf /"}, ToolPermissionContext(tool_use_id="tu-9"))
        assert result.behavior == "deny"
        assert result.message == "nope"
        assert result.interrupt is True

    asyncio.run(run())


def test_session_set_permission_mode_and_set_model_delegate_to_client() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session, _knowledge = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))
        await session.set_permission_mode("acceptEdits")
        await session.set_model("claude-opus-5")
        await session.set_model(None)
        assert fake.permission_mode_calls == ["acceptEdits"]
        assert fake.model_calls == ["claude-opus-5", None]

    asyncio.run(run())


_EAGER_QUERY = [{"name": "payroll", "query": {"value": "工资"}}]


def test_eager_knowledge_timeout_leaves_the_prompt_and_reports_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(_queries: list[object], _session_id: str) -> str:
        await asyncio.sleep(30)
        return "late"

    seen: dict[str, object] = {}

    def factory(options: object) -> FakeClaudeSDKClient:
        seen["options"] = options
        return FakeClaudeSDKClient()

    async def run() -> None:
        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        request = RuntimeLaunchRequest(
            session_id="s1",
            system_prompt_append="stay",
            eager_knowledge_queries=_EAGER_QUERY,
            knowledge_eager_invoker=slow,
        )
        _session, outcome = await runtime.open("s1", build_options(request))
        assert outcome.status == "failed"
        assert outcome.reason == "budget_timeout"
        opened = seen["options"]
        assert opened.system_prompt == {"type": "preset", "preset": "claude_code", "append": "stay"}

    monkeypatch.setattr(car, "EAGER_KNOWLEDGE_BUDGET_SECONDS", 0.01)
    asyncio.run(run())


def test_eager_knowledge_rejection_does_not_enter_the_prompt() -> None:
    async def reject(_queries: list[object], _session_id: str) -> str:
        raise car.EagerKnowledgeError("rejected")

    seen: dict[str, object] = {}

    def factory(options: object) -> FakeClaudeSDKClient:
        seen["options"] = options
        return FakeClaudeSDKClient()

    async def run() -> None:
        runtime = ClaudeAgentSdkRuntime(client_factory=factory)
        request = RuntimeLaunchRequest(
            session_id="s1",
            system_prompt_append="stay",
            eager_knowledge_queries=_EAGER_QUERY,
            knowledge_eager_invoker=reject,
        )
        _session, outcome = await runtime.open("s1", build_options(request))
        assert outcome.status == "failed"
        assert outcome.reason == "rejected"
        assert seen["options"].system_prompt == {"type": "preset", "preset": "claude_code", "append": "stay"}

    asyncio.run(run())


def test_eager_knowledge_empty_and_success_outcomes() -> None:
    async def run() -> None:
        async def blank(_queries: list[object], _session_id: str) -> str:
            return "  "

        async def hit(_queries: list[object], _session_id: str) -> str:
            return "工资制度"

        empty_seen: dict[str, object] = {}

        def empty_factory(options: object) -> FakeClaudeSDKClient:
            empty_seen["options"] = options
            return FakeClaudeSDKClient()

        empty_runtime = ClaudeAgentSdkRuntime(client_factory=empty_factory)
        empty_request = RuntimeLaunchRequest(
            session_id="s1",
            eager_knowledge_queries=_EAGER_QUERY,
            knowledge_eager_invoker=blank,
        )
        _session, empty = await empty_runtime.open("s1", build_options(empty_request))
        assert empty.status == "empty"
        assert empty_seen["options"].system_prompt is None

        hit_seen: dict[str, object] = {}

        def hit_factory(options: object) -> FakeClaudeSDKClient:
            hit_seen["options"] = options
            return FakeClaudeSDKClient()

        hit_runtime = ClaudeAgentSdkRuntime(client_factory=hit_factory)
        hit_request = RuntimeLaunchRequest(
            session_id="s1",
            eager_knowledge_queries=_EAGER_QUERY,
            knowledge_eager_invoker=hit,
        )
        _session, injected = await hit_runtime.open("s1", build_options(hit_request))
        assert injected.status == "injected"
        assert hit_seen["options"].system_prompt["append"].endswith("工资制度")

    asyncio.run(run())


def test_eager_invoker_drops_error_results() -> None:
    from core.agent_sdk.adapters.node_knowledge_invoker import NodeKnowledgeInvoker

    async def run() -> None:
        invoker = NodeKnowledgeInvoker(
            node_url="http://node",
            app_id="app",
            runtime_role="preview",
            instance_id="i",
            generation=1,
            token="t",
        )

        async def rejected(**_kwargs: object) -> dict[str, object]:
            return {"is_error": True, "content": [{"type": "text", "text": "unknown_session_actor"}]}

        invoker._post = rejected  # type: ignore[method-assign]
        with pytest.raises(car.EagerKnowledgeError) as error:
            await invoker.eager(_EAGER_QUERY, "s1")
        assert error.value.reason == "rejected"

        async def mixed(**_kwargs: object) -> dict[str, object]:
            name = _kwargs["tool_parameters"]["set_name"]  # type: ignore[index]
            if name == "bad":
                return {"is_error": True, "content": [{"type": "text", "text": "unknown_session_actor"}]}
            return {"content": [{"type": "text", "text": "工资制度"}]}

        invoker._post = mixed  # type: ignore[method-assign]
        text = await invoker.eager(
            [{"name": "bad", "query": {"value": "x"}}, {"name": "good", "query": {"value": "工资"}}],
            "s1",
        )
        assert text == "工资制度"
        assert "unknown_session_actor" not in text

    asyncio.run(run())

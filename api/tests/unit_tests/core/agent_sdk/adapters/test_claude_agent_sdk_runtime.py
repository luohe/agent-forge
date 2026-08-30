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

from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from core.agent_sdk.adapters import claude_agent_sdk_runtime as car
from core.agent_sdk.adapters.claude_agent_sdk_runtime import (
    WORKSPACE_CWD,
    ClaudeAgentSdkRuntime,
    RuntimeLaunchRequest,
    SdkMessageTranslator,
    build_options,
)
from core.agent_sdk.application.runner.sdk_runtime_port import (
    SdkResult,
    SdkTextDelta,
    SdkToolEvent,
)

# --- SDK object builders (real dataclasses) ---------------------------------


def _partial_text(text: str, *, uuid: str = "se-1", session_id: str = "sdk-1") -> StreamEvent:
    """A StreamEvent carrying one Anthropic ``content_block_delta`` text_delta."""
    return StreamEvent(
        uuid=uuid,
        session_id=session_id,
        event={"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
    )


def _assistant_text(text: str, *, session_id: str = "sdk-1") -> AssistantMessage:
    return AssistantMessage(content=[TextBlock(text=text)], model="opus", session_id=session_id, uuid="am-1")


def _assistant_tool_use(tool_use_id: str, name: str = "Read", *, session_id: str = "sdk-1") -> AssistantMessage:
    return AssistantMessage(
        content=[ToolUseBlock(id=tool_use_id, name=name, input={"file_path": "/x"})],
        model="opus",
        session_id=session_id,
        uuid="am-2",
    )


def _user_tool_result(tool_use_id: str, *, session_id: str = "sdk-1") -> UserMessage:
    return UserMessage(
        content=[ToolResultBlock(tool_use_id=tool_use_id, content="ok")],
        uuid="um-1",
    )


def _success_result(text: str = "done", *, session_id: str = "sdk-1") -> ResultMessage:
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


# --- build_options -----------------------------------------------------------


def test_build_options_opens_all_tools_and_settings() -> None:
    o = build_options(RuntimeLaunchRequest(session_id="s1"))
    assert {"Read", "Write", "Edit", "Grep", "Glob", "Bash", "WebSearch"} <= set(o.allowed_tools)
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
    assert o.model == "claude-opus-4-5"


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


def test_tool_use_block_maps_to_tool_event() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_assistant_tool_use("tu-1", name="Read"))
    events = [m for m in out if isinstance(m, SdkToolEvent)]
    assert len(events) == 1
    assert events[0].kind == "tool_use"
    assert events[0].tool_use_id == "tu-1"
    assert events[0].name == "Read"


def test_tool_result_block_maps_to_tool_event() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_user_tool_result("tu-1"))
    events = [m for m in out if isinstance(m, SdkToolEvent)]
    assert len(events) == 1
    assert events[0].kind == "tool_result"
    assert events[0].tool_use_id == "tu-1"


def test_success_result_maps_to_success_sdk_result() -> None:
    t = SdkMessageTranslator()
    out = t.translate(_success_result("done"))
    results = [m for m in out if isinstance(m, SdkResult)]
    assert len(results) == 1
    assert results[0].status == "success"
    assert results[0].result_text == "done"
    assert results[0].metadata.get("model_usage") is not None or "usage" in results[0].metadata


def test_aborted_result_maps_to_aborted_sdk_result() -> None:
    t = SdkMessageTranslator()
    for reason in ("aborted_streaming", "aborted_tools"):
        out = SdkMessageTranslator().translate(_aborted_result(terminal_reason=reason))
        results = [m for m in out if isinstance(m, SdkResult)]
        assert len(results) == 1
        assert results[0].status == "aborted"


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


# --- runtime session behaviour (fake ClaudeSDKClient) ------------------------


class FakeClaudeSDKClient:
    """Minimal stand-in for ClaudeSDKClient used to drive the adapter session."""

    def __init__(self) -> None:
        self.connect_calls = 0
        self.query_calls: list[str] = []
        self.interrupt_calls = 0
        self.disconnect_calls = 0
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
            yield item

    async def interrupt(self) -> None:
        self.interrupt_calls += 1

    async def disconnect(self) -> None:
        self.disconnect_calls += 1

    # test hooks
    async def feed(self, message: object) -> None:
        await self._inbox.put(message)

    async def stop_stream(self) -> None:
        await self._inbox.put(self._end)


def test_open_connects_and_send_queries() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))
        assert fake.connect_calls == 1

        await session.send("hello")
        assert fake.query_calls == ["hello"]

        await session.interrupt()
        assert fake.interrupt_calls == 1

        await session.disconnect()
        assert fake.disconnect_calls == 1

    asyncio.run(run())


def test_session_messages_translate_sdk_stream_to_neutral() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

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


def test_session_messages_called_once_per_session() -> None:
    async def run() -> None:
        fake = FakeClaudeSDKClient()
        runtime = ClaudeAgentSdkRuntime(client_factory=lambda options: fake)
        session = await runtime.open("s1", build_options(RuntimeLaunchRequest(session_id="s1")))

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


def test_session_reader_gets_and_projects_messages(monkeypatch) -> None:
    async def run() -> None:
        messages = [
            _FakeSessionMessage("user", "u-1", {"role": "user", "content": "hi"}),
            _FakeSessionMessage(
                "assistant",
                "a-1",
                {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
            ),
        ]
        monkeypatch.setattr(car, "get_session_messages", lambda session_id, directory=None: messages)
        reader = car.ClaudeSdkSessionReader(directory="/app-data/workspace")
        rows = await reader.get_session_messages("s-1")
        assert rows[0] == {"id": "u-1", "role": "user", "content": "hi", "created_at": 0}
        assert rows[1] == {"id": "a-1", "role": "assistant", "content": "hello", "created_at": 0}

    asyncio.run(run())

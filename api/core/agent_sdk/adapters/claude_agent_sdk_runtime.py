"""ClaudeAgentSdkRuntime — the sole ``claude_agent_sdk`` integration point.

This adapter implements the Task 4 :class:`SdkRuntimePort` / :class:`RuntimeSession`
Protocols against a real ``ClaudeSDKClient``. It is the *only* production module
allowed to ``import claude_agent_sdk`` (enforced by the Task 5 Step 4 import
scan); every other layer speaks the neutral :class:`SdkMessage` union.

Two responsibilities live here:

- **``build_options``** turns a backend-neutral :class:`RuntimeLaunchRequest` into
  a ``ClaudeAgentOptions`` that opens the App container's full tool set with
  ``setting_sources=["project","local","user"]``, partial streaming on, the
  workspace as ``cwd``, ``CLAUDE_CONFIG_DIR`` in ``env``, and no external
  ``session_store`` (resume reads the local ``claude/`` transcripts).
- **``SdkMessageTranslator``** projects the SDK's real message objects
  (``StreamEvent`` / ``AssistantMessage`` / ``UserMessage`` / ``ResultMessage``)
  onto the neutral union. The key subtlety (architecture §6, plan Task 5): text
  streamed as ``StreamEvent`` partial deltas must not be re-emitted when the
  complete ``AssistantMessage`` for the same run arrives — the complete text is
  only degraded to a single delta when no partial was seen that run.
"""

from __future__ import annotations

import asyncio
import dataclasses
import xml.etree.ElementTree as ET
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ConversationResetMessage,
    HookEventMessage,
    MirrorErrorMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultError,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    get_session_info,
    get_session_messages,
    list_sessions,
)

from core.agent_sdk.application.runner.sdk_runtime_port import (
    InteractionKind,
    InteractionRequest,
    PermissionHandler,
    RuntimeSession,
    SdkMessage,
    SdkResult,
    SdkRuntimePort,
    SdkSystemNotice,
    SdkTextDelta,
    SdkToolEvent,
)

# Container-fixed paths (Global Constraints / Task 0 freeze): the session cwd and
# the Claude config dir are the two persisted mounts; nothing else is writable.
WORKSPACE_CWD = "/app-data/workspace"
CLAUDE_CONFIG_DIR = "/app-data/claude"

# Tool policy authoritative set. MUST stay aligned (entry-by-entry) with the
# frontend BUILTIN_TOOLS at web/features/agent-v2/agent-composer/builtin-tools.ts
# — there is no generated contract, so the two are kept in sync by hand.
#
# Four tiers layer on top of this full set:
#   - visible: the tools the whitelist UI renders; a stored whitelist names only
#     these, and DEFAULT_TOOLS is exactly this set.
#   - _ALWAYS_ON_TOOLS: the agent's own todo tracking (Task*). Injected into every
#     launch by _expand_tools regardless of the whitelist, so narrowing the
#     whitelist can never strand the agent without its todo tools.
#   - _BACKGROUND_TASK_TOOLS: pulled in only as a dependency of a shell/subagent
#     tool (see _TOOL_DEPENDENCIES), never on their own.
#   - disabled: AskUserQuestion / ListMcpResourcesTool / ReadMcpResourceTool /
#     ExitPlanMode — carried in ALL_TOOLS for parity, and filtered out of any
#     launch by _expand_tools.
ALL_TOOLS = (
    # Visible in the whitelist UI (frontend VISIBLE_TOOLS).
    "Read",
    "Write",
    "Edit",
    "Grep",
    "Glob",
    "Bash",
    "WebSearch",
    "WebFetch",
    "Agent",
    # Hidden, always-on: the agent's own todo tracking (replaces the deprecated
    # TodoWrite; SDK v2.1.142+ uses these instead). Injected on every launch by
    # _expand_tools — see _ALWAYS_ON_TOOLS.
    "TaskCreate",
    "TaskUpdate",
    "TaskGet",
    "TaskList",
    # Hidden, dependency-only: background task management for shell/subagent runs.
    "Monitor",
    "TaskOutput",
    "TaskStop",
    # Disabled: parity-only, never launched (no HITL reverse channel / MCP wiring).
    "AskUserQuestion",
    "ListMcpResourcesTool",
    "ReadMcpResourceTool",
    "ExitPlanMode",
)

# Tools that never launch: kept in ALL_TOOLS only for frontend parity.
_DISABLED_TOOLS = frozenset({"AskUserQuestion", "ListMcpResourcesTool", "ReadMcpResourceTool", "ExitPlanMode"})

# The agent's own todo tracking. Injected into every launch by _expand_tools,
# whatever the whitelist, so narrowing the whitelist never strands the agent
# without its todo tools.
_ALWAYS_ON_TOOLS = ("TaskCreate", "TaskUpdate", "TaskGet", "TaskList")

# Background task management, pulled in only when a tool that can spawn background
# work is present (see _TOOL_DEPENDENCIES).
_BACKGROUND_TASK_TOOLS = ("Monitor", "TaskOutput", "TaskStop")

# A visible tool → the hidden tools it drags in when enabled.
_TOOL_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "Bash": _BACKGROUND_TASK_TOOLS,
    "Agent": _BACKGROUND_TASK_TOOLS,
}

# The whitelist an unconfigured agent is treated as having: exactly the visible
# tools. _expand_tools then layers on the always-on todo tools and any
# background-task dependencies, so the named tiers are excluded here to keep this
# the pure visible set.
DEFAULT_TOOLS = tuple(
    tool
    for tool in ALL_TOOLS
    if tool not in _DISABLED_TOOLS and tool not in _ALWAYS_ON_TOOLS and tool not in _BACKGROUND_TASK_TOOLS
)


# Tools that reach the shell / network / subagent spawning. Under an interactive
# permission mode these are the calls worth gating through can_use_tool, so they
# are kept OUT of the SDK auto-approve ``allowed_tools`` subset (a bare allowed
# entry would shadow the callback — SDK warns CLAUDE_SDK_CAN_USE_TOOL_SHADOWED).
# Read-only / editing tools stay auto-approved; the permission mode still governs
# edits (acceptEdits vs default) inside the SDK.
_DANGEROUS_TOOLS = frozenset({"Bash", "WebSearch", "WebFetch", "Agent"})

# Permission modes that never invoke can_use_tool (everything auto-approved or
# hard-denied without a prompt). Under these the adapter keeps the legacy shape:
# tools == allowed_tools, no handler wired.
_NON_INTERACTIVE_MODES = frozenset({"bypassPermissions", "dontAsk"})


def _expand_tools(tools: list[str]) -> list[str]:
    """Resolve a requested tool list into the final set handed to the SDK.

    Drops disabled tools (never launchable), then pulls in the background-task
    dependencies of any shell/subagent tool present, and always appends the
    always-on todo tools so narrowing the whitelist never strands the agent
    without them. Order is preserved and duplicates removed so the whitelist
    stays deterministic.
    """
    resolved: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        if name in _DISABLED_TOOLS or name in seen:
            return
        seen.add(name)
        resolved.append(name)

    for tool in tools:
        _add(tool)
    for tool in tools:
        for dependency in _TOOL_DEPENDENCIES.get(tool, ()):
            _add(dependency)
    for tool in _ALWAYS_ON_TOOLS:
        _add(tool)
    return resolved


# Terminal reasons the CLI reports for an interrupted turn (§6.3 / SDK docs).
_ABORTED_TERMINAL_REASONS = frozenset({"aborted_streaming", "aborted_tools"})


@dataclass(frozen=True)
class RuntimeLaunchRequest:
    """Backend-neutral launch config for one Session's SDK client.

    ``options`` on the port is opaque; this is the concrete shape the Runner's
    composition root (Task 6) builds and hands to :func:`build_options`. The
    Provider credentials are injected into the container environment by the Node
    Agent (Task 8), never carried here.

    ``system_prompt_append`` / ``allowed_tools`` / ``max_turns`` / ``effort`` are
    the per-agent config knobs (第二期配置注入): when unset the container keeps its
    first-phase defaults (DEFAULT_TOOLS, no persona append, SDK-default caps), so
    an unconfigured launch is unchanged.

    ``permission_mode`` is the initial permission mode (决策 5). ``allowed_tools``
    is a historical name carrying the editor-chosen *model-visible* tool set
    (mapped to the SDK ``tools`` option), NOT the SDK auto-approve subset. When
    ``permission_mode`` is unset or a non-interactive mode (bypassPermissions /
    dontAsk) the launch keeps the legacy shape (tools == allowed_tools, no HITL);
    an interactive mode narrows the SDK auto-approve subset to the non-dangerous
    tools so dangerous ones fall through to ``can_use_tool``.
    """

    session_id: str
    model: str | None = None
    cwd: str = WORKSPACE_CWD
    claude_config_dir: str = CLAUDE_CONFIG_DIR
    resume: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)
    system_prompt_append: str | None = None
    allowed_tools: list[str] | None = None
    max_turns: int | None = None
    effort: str | None = None
    permission_mode: str | None = None


def _resolve_permission_mode(mode: str | None) -> str:
    """The initial mode handed to the SDK; unset keeps the legacy bypass default."""
    return mode or "bypassPermissions"


def _auto_approved_subset(tools: list[str], mode: str) -> list[str]:
    """The SDK ``allowed_tools`` (auto-approve) subset for the launch tool set.

    Non-interactive modes (bypass / dontAsk) never call the callback, so the whole
    set is auto-approved — the legacy shape (tools == allowed_tools). An
    interactive mode drops the dangerous tools from the auto-approve subset so
    they fall through to ``can_use_tool`` instead of being shadowed by a bare
    allow entry (SDK ``CLAUDE_SDK_CAN_USE_TOOL_SHADOWED``). The tools stay in the
    model-visible ``tools`` set either way; only their auto-approval changes.
    """
    if mode in _NON_INTERACTIVE_MODES:
        return list(tools)
    return [tool for tool in tools if tool not in _DANGEROUS_TOOLS]


def build_options(
    request: RuntimeLaunchRequest,
    *,
    can_use_tool: Any = None,
) -> ClaudeAgentOptions:
    """Build the ``ClaudeAgentOptions`` for one App container Session.

    ``can_use_tool`` is the adapter-level SDK callback (already bound to a
    :class:`PermissionHandler`); it is wired only under an interactive permission
    mode, so an unconfigured / bypass launch never gets a reverse channel.
    """
    env = {"CLAUDE_CONFIG_DIR": request.claude_config_dir, **request.extra_env}
    requested = list(request.allowed_tools) if request.allowed_tools else list(DEFAULT_TOOLS)
    tools = _expand_tools(requested)
    mode = _resolve_permission_mode(request.permission_mode)
    interactive = mode not in _NON_INTERACTIVE_MODES
    allowed = _auto_approved_subset(tools, mode)
    system_prompt = _append_system_prompt(request.system_prompt_append)
    return ClaudeAgentOptions(
        tools=tools,
        allowed_tools=allowed,
        setting_sources=["project", "local", "user"],
        include_partial_messages=True,
        permission_mode=mode,
        can_use_tool=can_use_tool if interactive else None,
        cwd=request.cwd,
        env=env,
        model=request.model,
        session_id=request.session_id,
        resume=request.resume,
        session_store=None,
        system_prompt=system_prompt,
        max_turns=request.max_turns,
        effort=request.effort,
    )


def _append_system_prompt(append: str | None) -> Any:
    """Append the agent persona onto the claude_code preset (决策 1: 追加式).

    Keeps Claude Code's tool-use discipline as the base and layers the agent's
    persona on top, rather than replacing the whole system prompt. ``None`` (no
    persona configured) leaves the SDK on its own default prompt.
    """
    if not append:
        return None
    return {"type": "preset", "preset": "claude_code", "append": append}


class SdkMessageTranslator:
    """Projects real SDK messages to the neutral :class:`SdkMessage` union.

    Stateful within a run: :meth:`translate` tracks whether any partial text
    delta was seen so the matching complete ``AssistantMessage`` text is dropped
    (avoiding duplicate answer text). A ``ResultMessage`` closes the run and
    resets that flag for the next one.
    """

    def __init__(self) -> None:
        self._saw_partial_text = False
        # The current Anthropic message.id, learned from a StreamEvent
        # ``message_start`` and reused for that message's ``content_block_delta``
        # events (which do not repeat the id). Lets the front-end merge partial
        # deltas with the complete AssistantMessage by message_id.
        self._stream_message_id: str | None = None

    def translate(self, message: Any) -> list[SdkMessage]:
        if isinstance(message, StreamEvent):
            return self._translate_stream_event(message)
        if isinstance(message, AssistantMessage):
            return self._translate_assistant(message)
        if isinstance(message, UserMessage):
            return self._translate_user(message)
        if isinstance(message, ResultMessage):
            return self._translate_result(message)
        # Full passthrough: system / task_* / rate-limit / conversation-reset /
        # hook / mirror-error are no longer dropped — they become a neutral
        # SdkSystemNotice so the front-end can render or route them (rendering is
        # a UX choice, not a backend filter).
        notice = self._translate_system(message)
        if notice is not None:
            return [notice]
        # Truly unknown / unmodeled kind: ignore rather than crash the reader.
        return []

    def _translate_system(self, message: Any) -> SdkSystemNotice | None:
        # SystemMessage covers init and its task_* subclasses (all carry
        # subtype+data). The standalone event types map to a stable system_type.
        if isinstance(message, SystemMessage):
            return SdkSystemNotice(
                system_type=message.subtype,
                data=dict(message.data) if isinstance(message.data, dict) else {},
                sdk_session_id=getattr(message, "session_id", None),
                uuid=getattr(message, "uuid", None),
                parent_tool_use_id=getattr(message, "parent_tool_use_id", None),
            )
        if isinstance(message, RateLimitEvent):
            return SdkSystemNotice(
                system_type="rate_limit",
                data={"rate_limit_info": getattr(message, "rate_limit_info", None)},
                sdk_session_id=getattr(message, "session_id", None),
                uuid=getattr(message, "uuid", None),
            )
        if isinstance(message, ConversationResetMessage):
            return SdkSystemNotice(
                system_type="conversation_reset",
                data={"new_conversation_id": getattr(message, "new_conversation_id", None)},
                sdk_session_id=getattr(message, "session_id", None),
                uuid=getattr(message, "uuid", None),
            )
        if isinstance(message, HookEventMessage):
            return SdkSystemNotice(
                system_type=f"hook.{getattr(message, 'hook_event_name', '')}",
                data=dict(message.data) if isinstance(getattr(message, "data", None), dict) else {},
                sdk_session_id=getattr(message, "session_id", None),
            )
        if isinstance(message, MirrorErrorMessage):
            return SdkSystemNotice(system_type="mirror_error", data={})
        return None

    def _translate_stream_event(self, message: StreamEvent) -> list[SdkMessage]:
        # message_start carries the message.id for the deltas that follow.
        event = message.event if isinstance(message.event, dict) else {}
        if event.get("type") == "message_start":
            inner = event.get("message")
            self._stream_message_id = inner.get("id") if isinstance(inner, dict) else None
        text = _extract_text_delta(message.event)
        if text is None:
            return []
        self._saw_partial_text = True
        return [
            SdkTextDelta(
                text=text,
                uuid=message.uuid,
                sdk_session_id=message.session_id,
                message_id=self._stream_message_id,
                parent_tool_use_id=message.parent_tool_use_id,
            )
        ]

    def _translate_assistant(self, message: AssistantMessage) -> list[SdkMessage]:
        out: list[SdkMessage] = []
        for block in message.content:
            if isinstance(block, ToolUseBlock):
                out.append(
                    SdkToolEvent(
                        kind="tool_use",
                        tool_use_id=block.id,
                        name=block.name,
                        payload=dict(block.input),
                        uuid=message.uuid,
                        sdk_session_id=message.session_id,
                        message_id=message.message_id,
                        parent_tool_use_id=message.parent_tool_use_id,
                    )
                )
            elif isinstance(block, TextBlock) and not self._saw_partial_text:
                # No partial delta streamed this run: degrade the complete text
                # to a single delta so the answer still reaches the front-end once.
                out.append(
                    SdkTextDelta(
                        text=block.text,
                        uuid=message.uuid,
                        sdk_session_id=message.session_id,
                        message_id=message.message_id,
                        parent_tool_use_id=message.parent_tool_use_id,
                    )
                )
                self._saw_partial_text = True
        return out

    def _translate_user(self, message: UserMessage) -> list[SdkMessage]:
        if not isinstance(message.content, list):
            return []
        tool_results = [block for block in message.content if isinstance(block, ToolResultBlock)]
        structured_result = message.tool_use_result if len(tool_results) == 1 else None
        return [
            SdkToolEvent(
                kind="tool_result",
                tool_use_id=block.tool_use_id,
                payload=_tool_result_payload(block, structured_result),
                uuid=message.uuid,
                sdk_session_id=None,
                parent_tool_use_id=message.parent_tool_use_id,
            )
            for block in tool_results
        ]

    def _translate_result(self, message: ResultMessage) -> list[SdkMessage]:
        self._saw_partial_text = False  # close the run; reset for the next one
        aborted = message.terminal_reason in _ABORTED_TERMINAL_REASONS
        failed = message.is_error or message.subtype != "success"
        status = "aborted" if aborted else "failed" if failed else "success"
        return [
            SdkResult(
                status=status,
                origin_kind=(message.origin or {}).get("kind"),
                result_text=message.result or "",
                metadata=_result_metadata(message),
                uuid=message.uuid,
                sdk_session_id=message.session_id,
            )
        ]


def _extract_text_delta(event: dict[str, Any]) -> str | None:
    """Pull incremental text from a raw Anthropic ``content_block_delta`` event."""
    if event.get("type") != "content_block_delta":
        return None
    delta = event.get("delta")
    if not isinstance(delta, dict) or delta.get("type") != "text_delta":
        return None
    text = delta.get("text")
    return text if isinstance(text, str) and text else None


def _tool_result_payload(
    block: ToolResultBlock,
    structured_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"content": block.content}
    if block.is_error is not None:
        payload["is_error"] = block.is_error
    if structured_result is not None:
        payload["structured_result"] = structured_result
    return payload


def _result_metadata(message: ResultMessage) -> dict[str, Any]:
    """Carry usage and safe terminal diagnostics across the SDK boundary."""
    metadata: dict[str, Any] = {}
    if message.usage is not None:
        metadata["usage"] = message.usage
    if message.model_usage is not None:
        metadata["model_usage"] = message.model_usage
    if message.stop_reason is not None:
        metadata["stop_reason"] = message.stop_reason
    if message.total_cost_usd is not None:
        metadata["total_cost_usd"] = message.total_cost_usd
    if message.is_error or message.subtype != "success":
        metadata["subtype"] = message.subtype
        if message.terminal_reason is not None:
            metadata["terminal_reason"] = message.terminal_reason
        if message.api_error_status is not None:
            metadata["api_error_status"] = message.api_error_status
        if message.errors:
            metadata["errors"] = list(message.errors)
    return metadata


class _ClaudeRuntimeSession:
    """One Session's live ``ClaudeSDKClient`` channel (implements RuntimeSession).

    ``messages()`` is the single long-lived output reader for the Session (§6.1):
    it iterates ``client.receive_messages()`` once and refuses a second call so
    the "one reader per client" invariant holds. Each SDK message is translated
    to zero or more neutral :class:`SdkMessage` values.
    """

    def __init__(self, client: ClaudeSDKClient) -> None:
        self._client = client
        self._translator = SdkMessageTranslator()
        self._reader_started = False

    async def send(self, text: str) -> None:
        await self._client.query(text)

    def messages(self) -> AsyncIterator[SdkMessage]:
        if self._reader_started:
            raise RuntimeError("messages() already consumed: one output reader per Session (§6.1)")
        self._reader_started = True

        async def _gen() -> AsyncIterator[SdkMessage]:
            try:
                async for sdk_message in self._client.receive_messages():
                    for neutral in self._translator.translate(sdk_message):
                        yield neutral
            except ResultError:
                # SDK 0.2.140+ raises this after yielding the terminal error
                # ResultMessage. The translator already emitted that result, so
                # ending the reader here avoids a duplicate terminal event.
                return

        return _gen()

    async def interrupt(self) -> None:
        await self._client.interrupt()

    async def set_permission_mode(self, mode: str) -> None:
        await self._client.set_permission_mode(mode)

    async def set_model(self, model: str | None) -> None:
        await self._client.set_model(model)

    async def disconnect(self) -> None:
        await self._client.disconnect()


# Tool names whose call surfaces as a specific interaction kind rather than a
# generic tool-permission approval. Everything else is ``tool_permission``.
_INTERACTION_KIND_BY_TOOL: dict[str, InteractionKind] = {
    "AskUserQuestion": "ask_question",
    "ExitPlanMode": "exit_plan",
}


def _is_interactive(options: Any) -> bool:
    """Whether this launch runs under an interactive permission mode.

    Reads the resolved ``permission_mode`` off the built ``ClaudeAgentOptions``;
    non-interactive modes (bypass / dontAsk) never call ``can_use_tool``, so the
    reverse channel is not wired for them.
    """
    mode = getattr(options, "permission_mode", None)
    return mode is not None and mode not in _NON_INTERACTIVE_MODES


def _bind_can_use_tool(handler: PermissionHandler) -> Any:
    """Adapt a neutral :class:`PermissionHandler` into the SDK ``can_use_tool``.

    This is the ONLY place SDK permission types meet the neutral HITL contract:
    it mints an :class:`InteractionRequest` from the real
    ``ToolPermissionContext``, awaits the actor's :class:`InteractionDecision`,
    and maps it back to a ``PermissionResultAllow`` / ``PermissionResultDeny``.
    The SDK may invoke this concurrently (one waiter per tool_use_id) and may
    cancel it (control_cancel_request / disconnect); cancellation propagates as
    ``CancelledError`` so the actor's broker can drop the pending future.
    """

    async def _can_use_tool(
        tool_name: str,
        input_data: dict[str, Any],
        context: ToolPermissionContext,
    ) -> PermissionResultAllow | PermissionResultDeny:
        request = InteractionRequest(
            tool_use_id=context.tool_use_id or "",
            kind=_INTERACTION_KIND_BY_TOOL.get(tool_name, "tool_permission"),
            tool_name=tool_name,
            tool_input=dict(input_data),
            title=context.title,
            display_name=context.display_name,
            description=context.description,
            blocked_path=context.blocked_path,
            suggestions_available=bool(context.suggestions),
        )
        decision = await handler(request)
        if decision.behavior == "allow":
            return PermissionResultAllow(updated_input=decision.updated_input)
        return PermissionResultDeny(message=decision.message, interrupt=decision.interrupt)

    return _can_use_tool


class ClaudeAgentSdkRuntime:
    """Opens a real ``ClaudeSDKClient`` per Session (implements SdkRuntimePort).

    ``client_factory`` is injected so tests can drive a fake client; in
    production it defaults to constructing a real ``ClaudeSDKClient`` from the
    ``ClaudeAgentOptions`` produced by :func:`build_options`.
    """

    def __init__(self, client_factory: Callable[[ClaudeAgentOptions], ClaudeSDKClient] | None = None) -> None:
        self._client_factory = client_factory or _default_client_factory

    async def open(
        self,
        session_id: str,
        options: Any,
        permission_handler: PermissionHandler | None = None,
    ) -> RuntimeSession:
        resolved = await self._resolve_create_or_resume(session_id, options)
        if permission_handler is not None and _is_interactive(resolved):
            resolved = dataclasses.replace(resolved, can_use_tool=_bind_can_use_tool(permission_handler))
        client = self._client_factory(resolved)
        await client.connect()
        return _ClaudeRuntimeSession(client)

    async def _resolve_create_or_resume(self, session_id: str, options: Any) -> Any:
        """Pick create vs resume for this open, by whether the session already exists.

        The platform ``session_id`` is used as the CLI ``--session-id`` (create)
        the first time a Session opens. Its transcript persists in the
        bind-mounted ``claude/`` dir, but the in-memory ``SessionRegistry`` is
        cleared whenever the Runner process restarts / the container is rebuilt.
        On the next open of that same id the CLI record still exists, so a second
        create fails with "Session ID ... is already in use". We therefore probe
        the local transcripts (``get_session_info`` reads the same ``claude/``
        files) and, when the session already exists, resume it instead — dropping
        ``session_id`` since ``resume`` and ``session_id`` are mutually exclusive.

        The probe is a synchronous file read, so it runs in a thread to keep the
        Runner event loop responsive (consistent with ``ClaudeSdkSessionReader``).
        """
        directory = getattr(options, "cwd", None)
        info = await asyncio.to_thread(get_session_info, session_id, directory=directory)
        if info is not None:
            return dataclasses.replace(options, session_id=None, resume=session_id)
        return dataclasses.replace(options, session_id=session_id, resume=None)


def _default_client_factory(options: ClaudeAgentOptions) -> ClaudeSDKClient:
    return ClaudeSDKClient(options=options)


class ClaudeSdkSessionReader:
    """Read-only SDK session projection for the Runner's list/get endpoints.

    Implements the Runner surface's ``SessionReader`` Protocol (structurally, no
    import cycle) by wrapping the SDK's synchronous ``list_sessions`` /
    ``get_session_messages`` — which read the local ``claude/`` transcript files —
    and shaping their objects into the plain dict rows ``message_projection``
    expects. The blocking file reads run in a thread so the asyncio Runner loop is
    never stalled. ``directory`` is the session workspace (the SDK ``cwd``).

    This lives in the adapter because it is the only layer permitted to import
    ``claude_agent_sdk``; the Runner surface stays SDK-agnostic behind its Protocol.
    """

    def __init__(self, directory: str | None = None) -> None:
        self._directory = directory

    async def list_sessions(self) -> list[dict[str, Any]]:
        infos = await asyncio.to_thread(list_sessions, directory=self._directory)
        return [_session_info_to_row(info) for info in infos]

    async def get_session_messages(self, session_id: str) -> list[dict[str, Any]]:
        messages = await asyncio.to_thread(get_session_messages, session_id, directory=self._directory)
        return _project_transcript(messages)


def _session_info_to_row(info: Any) -> dict[str, Any]:
    """Project one ``SDKSessionInfo`` to a ``{session_id, title, updated_at}`` row."""
    return {
        "session_id": info.session_id,
        "title": info.custom_title or info.summary or "",
        "updated_at": info.last_modified,
    }


@dataclass
class _ToolEvent:
    """One tool call, paired with its result once the matching block arrives."""

    tool_use_id: str
    name: str
    args: dict[str, Any]
    result: Any = None
    is_error: bool = False
    has_result: bool = False

    def to_row(self) -> dict[str, Any]:
        row: dict[str, Any] = {"tool_use_id": self.tool_use_id, "name": self.name, "args": self.args}
        if self.has_result:
            row["result"] = self.result
        row["is_error"] = self.is_error
        return row


@dataclass
class _AssistantTurn:
    """Assistant fragments sharing one Anthropic ``message.id``, merged into one row."""

    message_id: str
    run_id: str | None
    text: str = ""
    tool_events: list[_ToolEvent] = field(default_factory=list)

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.message_id,
            "role": "assistant",
            "content": self.text,
            "created_at": 0,
            "run_id": self.run_id,
            "tool_events": [event.to_row() for event in self.tool_events],
        }


_TASK_NOTIFICATION_STATUSES = frozenset({"completed", "failed", "stopped", "killed"})


def _task_notification_tool_use_id(content: str, known_tool_use_ids: set[str]) -> str | None:
    """Best-effort recognition of an SDK task notification in provenance-free history."""
    try:
        root = ET.fromstring(content.strip())
    except ET.ParseError:
        return None
    if root.tag != "task-notification":
        return None

    task_id = root.findtext("task-id", default="").strip()
    tool_use_id = root.findtext("tool-use-id", default="").strip()
    status = root.findtext("status", default="").strip()
    if not task_id or not tool_use_id or status not in _TASK_NOTIFICATION_STATUSES:
        return None
    if tool_use_id not in known_tool_use_ids:
        return None
    return tool_use_id


def _known_tool_use_ids(messages: list[Any]) -> set[str]:
    """Collect tool call ids before classifying provenance-free user strings."""
    ids: set[str] = set()
    for message in messages:
        if message.type != "assistant":
            continue
        raw = message.message
        content = raw.get("content") if isinstance(raw, dict) else raw
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                tool_use_id = block.get("id")
                if isinstance(tool_use_id, str) and tool_use_id:
                    ids.add(tool_use_id)
    return ids


def _project_transcript(messages: list[Any]) -> list[dict[str, Any]]:
    """Aggregate SDK ``SessionMessage`` objects into projection rows by turn.

    The SDK filters most transcript noise (``_is_visible_message`` keeps only
    user/assistant, drops meta/sidechain), so this shapes the survivors:

    - A string user message becomes one user row, except a complete
      ``task-notification`` envelope with required fields, a terminal status, and a
      ``tool-use-id`` found in this history. The public ``SessionMessage`` omits
      origin, so this is intentionally a strict best-effort classification.
    - A user message whose ``content`` is a list holds ``tool_result`` blocks →
      not a row of its own; each result is stashed for pairing.
    - Adjacent-or-not assistant fragments that share one Anthropic ``message.id``
      collapse into one assistant row (``content`` = joined text, ``tool_events``
      = its ``tool_use`` blocks). ``thinking`` blocks are dropped (MVP).
    - Each ``tool_use`` is then paired with its ``tool_result`` by
      ``tool_use_id``, filling ``result``/``is_error`` (``is_error`` None → False).

    ``created_at`` stays 0: the SDK's ``SessionMessage`` no longer carries the
    transcript's top-level timestamp.
    """
    tool_results: dict[str, tuple[Any, bool]] = {}
    known_tool_use_ids = _known_tool_use_ids(messages)
    turns: dict[str, _AssistantTurn] = {}
    # Rows in emission order; assistant entries are the mutable _AssistantTurn,
    # user entries the finished dict. Converted to plain rows at the end.
    ordered: list[dict[str, Any] | _AssistantTurn] = []

    for message in messages:
        raw = message.message
        content = raw.get("content") if isinstance(raw, dict) else raw
        if message.type == "user":
            if isinstance(content, str):
                if _task_notification_tool_use_id(content, known_tool_use_ids) is None:
                    ordered.append({"id": message.uuid, "role": "user", "content": content, "created_at": 0})
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        is_error = block.get("is_error")
                        tool_results[block.get("tool_use_id", "")] = (
                            block.get("content"),
                            False if is_error is None else bool(is_error),
                        )
            continue

        # assistant: merge fragments by message.id (falls back to uuid).
        message_id = raw.get("id") if isinstance(raw, dict) else None
        group_key = message_id or message.uuid
        turn = turns.get(group_key)
        if turn is None:
            turn = _AssistantTurn(message_id=group_key, run_id=message_id)
            turns[group_key] = turn
            ordered.append(turn)
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text":
                    turn.text += block.get("text", "")
                elif block_type == "tool_use":
                    turn.tool_events.append(
                        _ToolEvent(
                            tool_use_id=block.get("id", ""),
                            name=block.get("name", ""),
                            args=block.get("input", {}),
                        )
                    )
        elif isinstance(content, str):
            turn.text += content

    for turn in turns.values():
        for event in turn.tool_events:
            paired = tool_results.get(event.tool_use_id)
            if paired is not None:
                event.result, event.is_error = paired
                event.has_result = True

    return [entry.to_row() if isinstance(entry, _AssistantTurn) else entry for entry in ordered]


# Structural conformance: fail fast at import if the shapes drift from the port.
_PORT_CHECK: SdkRuntimePort = ClaudeAgentSdkRuntime()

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
import base64
import binascii
import dataclasses
import json
import logging
import os
import re
import signal
import sys
import xml.etree.ElementTree as ET
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ConversationResetMessage,
    HookEventMessage,
    HookMatcher,
    MirrorErrorMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    RateLimitEvent,
    ResultError,
    ResultMessage,
    SdkMcpTool,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
    get_session_info,
    get_session_messages,
    list_sessions,
    tool,
)
from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
from claude_agent_sdk.types import HookCallback

from core.agent_sdk.adapters.node_knowledge_invoker import EagerKnowledgeError
from core.agent_sdk.adapters.tool_result_artifacts import ToolResultArtifactStore
from core.agent_sdk.application.attachments.content import (
    AttachmentContent,
    AttachmentContentInvalidError,
    AttachmentContentNotFoundError,
    AttachmentContentTooLargeError,
    AttachmentContentUnsupportedError,
)
from core.agent_sdk.application.contracts import RuntimeAttachment, RuntimeUserInput, SessionMessageView
from core.agent_sdk.application.runner.knowledge_inject import KnowledgeInjectOutcome
from core.agent_sdk.application.runner.message_projection import project_message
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
    SdkThinkingDelta,
    SdkToolEvent,
)
from core.agent_sdk.permission_modes import (
    LaunchPermissionMode,
    SdkPermissionMode,
    is_launch_permission_mode,
)

# Container-fixed paths (Global Constraints / Task 0 freeze): the session cwd and
# the Claude config dir are the two persisted mounts; nothing else is writable.
WORKSPACE_CWD = "/app-data/workspace"
CLAUDE_CONFIG_DIR = "/app-data/claude"
EAGER_KNOWLEDGE_BUDGET_SECONDS = 3.0
# Claude Code reads this from the subprocess environment. Its own default is 10
# and it refuses anything above 15. Each retry uses a fresh API timeout.
CLAUDE_CODE_MAX_RETRIES = "2"

logger = logging.getLogger(__name__)

# Transcript writes lag behind query()/ResultMessage delivery. Keep correlation
# bounded so a slow filesystem cannot stall the actor's sole output reader for long.
_USER_UUID_RETRY_DELAYS = (0.0, 0.01, 0.02, 0.04, 0.08)

# The CLI's structuredPatch is private/unversioned input. This adapter exposes a
# small platform-owned artifact only after validating every retained field.
_EDIT_PATCH_MAX_HUNKS = 128
_EDIT_PATCH_MAX_LINES = 4_000
_EDIT_PATCH_MAX_LINE_BYTES = 16 * 1024
_EDIT_PATCH_MAX_BYTES = 512 * 1024
_EDIT_PATCH_MAX_SAFE_INTEGER = (1 << 53) - 1
_PENDING_EDIT_ARGS_MAX = 256
_TRANSCRIPT_MAX_SCAN_BYTES = 8 * 1024 * 1024
_TRANSCRIPT_MAX_LINE_BYTES = 1024 * 1024
_TRANSCRIPT_MAX_LINES = 20_000
_TRANSCRIPT_MAX_CANDIDATES = 256
_SESSION_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)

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
#   - disabled: MCP resource discovery tools carried in ALL_TOOLS for parity and
#     filtered out of launches until their runtime integration is available.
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
    # HITL tools surfaced through can_use_tool. EnterPlanMode is the visible
    # whitelist capability; ExitPlanMode is injected as its hidden dependency.
    "AskUserQuestion",
    "EnterPlanMode",
    "ExitPlanMode",
    # Disabled: parity-only until MCP resource wiring is available.
    "ListMcpResourcesTool",
    "ReadMcpResourceTool",
)

# Tools that never launch: kept in ALL_TOOLS only for frontend parity.
_DISABLED_TOOLS = frozenset({"ListMcpResourcesTool", "ReadMcpResourceTool"})

# The agent's own todo tracking. Injected into every launch by _expand_tools,
# whatever the whitelist, so narrowing the whitelist never strands the agent
# without its todo tools.
_ALWAYS_ON_TOOLS = ("TaskCreate", "TaskUpdate", "TaskGet", "TaskList")

# Dependency-only tools are omitted from the visible/default set and injected when
# their owning capability is enabled.
_BACKGROUND_TASK_TOOLS = ("Monitor", "TaskOutput", "TaskStop")
_DEPENDENCY_ONLY_TOOLS = (*_BACKGROUND_TASK_TOOLS, "ExitPlanMode")

# A visible tool → the hidden tools it drags in when enabled.
_TOOL_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "Bash": _BACKGROUND_TASK_TOOLS,
    "Agent": _BACKGROUND_TASK_TOOLS,
    "EnterPlanMode": ("ExitPlanMode",),
}

# The whitelist an unconfigured agent is treated as having: exactly the visible
# tools. _expand_tools then layers on the always-on todo tools and any
# background-task dependencies, so the named tiers are excluded here to keep this
# the pure visible set.
DEFAULT_TOOLS = tuple(
    tool
    for tool in ALL_TOOLS
    if tool not in _DISABLED_TOOLS and tool not in _ALWAYS_ON_TOOLS and tool not in _DEPENDENCY_ONLY_TOOLS
)


# Tools that mutate files, reach the shell/network, spawn agents, or explicitly
# require user interaction. They stay OUT of the SDK auto-approve subset (a bare
# allowed entry would shadow both the active permission mode and can_use_tool —
# SDK warns CLAUDE_SDK_CAN_USE_TOOL_SHADOWED). Read-only tools stay auto-approved.
_DANGEROUS_TOOLS = frozenset(
    {
        "Write",
        "Edit",
        "Bash",
        "WebSearch",
        "WebFetch",
        "Agent",
        "AskUserQuestion",
        "ExitPlanMode",
    }
)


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

    for tool_name in tools:
        _add(tool_name)
    for tool_name in tools:
        for dependency in _TOOL_DEPENDENCIES.get(tool_name, ()):
            _add(dependency)
    for tool_name in _ALWAYS_ON_TOOLS:
        _add(tool_name)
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

    ``permission_mode`` is the initial permission mode, including ``dontAsk``.
    ``allowed_tools`` is a historical name carrying the editor-chosen
    *model-visible* tool set (mapped to the SDK ``tools`` option).
    ``auto_approved_tools`` is the SDK auto-approve subset. ``None`` derives the
    current default, which excludes dangerous tools so a later switch into an
    interactive mode can still reach ``can_use_tool``. An explicit list is honored
    for visible tools, including dangerous ones the user chose to pre-approve.
    """

    session_id: str
    model: str | None = None
    cwd: str = WORKSPACE_CWD
    claude_config_dir: str = CLAUDE_CONFIG_DIR
    resume: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)
    system_prompt_append: str | None = None
    allowed_tools: list[str] | None = None
    auto_approved_tools: list[str] | None = None
    max_turns: int | None = None
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    permission_mode: LaunchPermissionMode | None = None
    # Dify tool bridge: resolved descriptors (plain dicts) carried from the
    # launch-config JSON, plus an optional container→Node invoker the @tool
    # handlers call to execute the tool in the backend process. Both are None
    # when no Dify tools are configured; the container then injects no MCP server.
    dify_tools: list[dict[str, Any]] | None = None
    dify_tool_invoker: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None
    # Knowledge retrieval (knowledge.sets): the unified ``knowledge_base_search``
    # tool descriptor (generated-query sets) plus its container→Node invoker, and
    # the eager (user-query) sets with their invoker for session-entry retrieval.
    # All are None when the agent configures no knowledge sets.
    knowledge_tools: list[dict[str, Any]] | None = None
    knowledge_tool_invoker: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None
    eager_knowledge_queries: list[dict[str, Any]] | None = None
    knowledge_eager_invoker: Callable[[list[dict[str, Any]], str], Awaitable[str]] | None = None


def _resolve_permission_mode(mode: LaunchPermissionMode | str | None) -> LaunchPermissionMode:
    """Resolve and validate the initial mode at the container trust boundary."""
    resolved = mode or "bypassPermissions"
    if not is_launch_permission_mode(resolved):
        raise ValueError(f"unsupported permission mode: {resolved}")
    return resolved


def _auto_approved_subset(tools: list[str]) -> list[str]:
    """Return the stable SDK auto-approve subset for the launch tool set.

    Dangerous tools remain model-visible but never receive a static allow rule.
    ``bypassPermissions`` can still approve them through the SDK mode itself; if
    the live session later switches to ``default``, they can fall through to the
    callback instead of remaining shadowed by launch-time configuration.
    """
    return [tool for tool in tools if tool not in _DANGEROUS_TOOLS]


def _resolve_auto_approved(tools: list[str], explicit: list[str] | None) -> list[str]:
    """Resolve the SDK auto-approve list for one launch.

    ``None`` keeps the derived default. An explicit list is the user's choice
    among visible tools. Hidden tools that are not dangerous (todo tracking and
    background-task helpers) stay auto-approved, because the editor does not
    show them. Hidden dangerous tools, such as ``ExitPlanMode``, are included
    only when the explicit list names them.
    """
    if explicit is None:
        return _auto_approved_subset(tools)
    chosen = set(explicit)
    visible = set(DEFAULT_TOOLS)
    return [tool for tool in tools if tool in chosen or (tool not in visible and tool not in _DANGEROUS_TOOLS)]


class _DynamicToolGate:
    """Mutable per-session deny policy consulted by every SDK tool call."""

    def __init__(self) -> None:
        self.disallowed_tools: frozenset[str] = frozenset()

    async def __call__(self, input_data: Any, _tool_use_id: str | None, _context: Any) -> dict[str, Any]:
        tool_name = input_data.get("tool_name") if isinstance(input_data, dict) else None
        if tool_name in self.disallowed_tools:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "Tool disabled by the current run execution policy",
                }
            }
        return {}


@dataclass(frozen=True)
class _EagerKnowledgeCarrier:
    """Private launch-time handle to eager (user-query) knowledge retrieval.

    The eager search is async and must resolve before the SDK session opens (the
    results live in the system prompt), so ``build_options`` stashes the payload +
    invoker + session id here rather than running it inline (it is a synchronous
    translator). :meth:`ClaudeAgentSdkRuntime.open` reads this back and performs
    the fetch, forwarding ``session_id`` so the Node can attribute the retrieval
    to the real requesting actor recorded at message/run entry.
    """

    queries: list[dict[str, Any]] | None = None
    invoker: Callable[[list[dict[str, Any]], str], Awaitable[str]] | None = None
    session_id: str | None = None


class _DifySessionIdentity:
    """Mutable per-Runner-session identity used only by Dify tool calls.

    Claude's create/resume id remains fixed for the lifetime of the SDK client.
    Each user input can instead supply a caller-owned key for stateful Dify
    executors; absent keys explicitly restore the platform-session fallback.
    """

    def __init__(self, fallback_session_id: str) -> None:
        self._fallback_session_id = fallback_session_id
        self._session_key: str | None = None

    def update(self, session_key: str | None) -> None:
        self._session_key = session_key or None

    def current(self) -> str:
        return self._session_key or self._fallback_session_id


class _ProgressRelay:
    """Per-session channel carrying workspace-import progress frames to the reader.

    The invoker emits ``tool_progress`` ticks while a long download runs; they must
    reach the ``messages()`` stream (which the SessionActor reads) interleaved with
    the SDK's own messages. ``build_options`` creates the relay and hands its
    ``emit`` down to the Dify tool handler; ``_ClaudeRuntimeSession.messages()``
    drains ``queue`` alongside ``receive_messages()``.
    """

    def __init__(self) -> None:
        # Progress is best-effort and can arrive for every 64 KiB downloaded.
        # Bound the channel so a slow SSE consumer cannot grow memory without
        # limit; when full, discard the oldest tick in favour of fresher bytes.
        self.queue: asyncio.Queue[SdkToolEvent] = asyncio.Queue(maxsize=64)

    def emit(self, tool_use_id: str, bytes_written: int, bytes_total: int | None) -> None:
        event = SdkToolEvent(
            kind="tool_progress",
            tool_use_id=tool_use_id,
            payload={"bytes_written": bytes_written, "bytes_total": bytes_total},
        )
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            try:
                self.queue.get_nowait()
                self.queue.put_nowait(event)
            except (asyncio.QueueEmpty, asyncio.QueueFull):
                # A concurrent consumer/producer won the race; dropping one
                # intermediate progress tick is safe and keeps emit non-blocking.
                pass


def build_options(
    request: RuntimeLaunchRequest,
    *,
    can_use_tool: Any = None,
) -> ClaudeAgentOptions:
    """Build the ``ClaudeAgentOptions`` for one App container Session.

    ``can_use_tool`` is the adapter-level SDK callback (already bound to a
    :class:`PermissionHandler`). It remains attached in every launch mode so a
    live session can switch from bypass to an interactive mode without rebuilding
    the SDK client; the SDK mode itself decides whether the callback is invoked.
    """
    env = {"CLAUDE_CONFIG_DIR": request.claude_config_dir, **request.extra_env}
    env["CLAUDE_CODE_MAX_RETRIES"] = CLAUDE_CODE_MAX_RETRIES
    requested = list(request.allowed_tools) if request.allowed_tools else list(DEFAULT_TOOLS)
    tools = _expand_tools(requested)
    mode = _resolve_permission_mode(request.permission_mode)
    allowed = _resolve_auto_approved(tools, request.auto_approved_tools)
    mcp_servers: dict[str, Any] = {}
    dify_invoker = request.dify_tool_invoker
    progress_relay = _ProgressRelay()
    dify_session_identity = _DifySessionIdentity(request.session_id)
    artifact_store = ToolResultArtifactStore(request.cwd, session_id=request.session_id)
    tool_tasks: set[asyncio.Task[Any]] = set()
    if request.dify_tools and dify_invoker is not None:
        dify_server = create_sdk_mcp_server("dify_tools")
        dify_tools = _build_dify_sdk_tools(
            request.dify_tools,
            dify_invoker,
            session_id=request.session_id,
            conversation_key_provider=dify_session_identity.current,
            request_context=lambda: dify_server["instance"].request_context,
            on_progress=progress_relay.emit,
            artifact_store=artifact_store,
            task_registry=tool_tasks,
        )
        dify_server = create_sdk_mcp_server("dify_tools", tools=dify_tools)
        mcp_servers = {"dify_tools": dify_server}
        # Dify tools are auto-approved (ADR 决策 2): a whole-tool allow entry is a
        # static, non-interceptable approval, matching the "全直接执行" contract.
        allowed = [*allowed, *(f"mcp__dify_tools__{d['name']}" for d in request.dify_tools)]
    knowledge_invoker = request.knowledge_tool_invoker
    if request.knowledge_tools and knowledge_invoker is not None:
        knowledge_tools = _build_dify_sdk_tools(
            request.knowledge_tools,
            knowledge_invoker,
            session_id=request.session_id,
            artifact_store=artifact_store,
            task_registry=tool_tasks,
        )
        mcp_servers["knowledge"] = create_sdk_mcp_server("knowledge", tools=knowledge_tools)
        # Knowledge retrieval is a read-only RAG lookup: auto-approve like Dify tools.
        allowed = [*allowed, *(f"mcp__knowledge__{d['name']}" for d in request.knowledge_tools)]
    dynamic_tool_gate = _DynamicToolGate()
    system_prompt = _append_system_prompt(request.system_prompt_append)
    options = ClaudeAgentOptions(
        tools=tools,
        allowed_tools=allowed,
        setting_sources=["project", "local", "user"],
        include_partial_messages=True,
        permission_mode=mode,
        can_use_tool=can_use_tool,
        mcp_servers=mcp_servers,
        strict_mcp_config=bool(mcp_servers),
        cwd=request.cwd,
        env=env,
        model=request.model,
        session_id=request.session_id,
        resume=request.resume,
        session_store=None,
        system_prompt=system_prompt,
        max_turns=request.max_turns,
        effort=request.effort,
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[cast(HookCallback, dynamic_tool_gate)])]},
        extra_args={"allow-dangerously-skip-permissions": None},
    )
    # Private adapter state shared with ``_ClaudeRuntimeSession``; this never
    # crosses the application contract or wire boundary.
    object.__setattr__(options, "_agentforge_dynamic_tool_gate", dynamic_tool_gate)
    object.__setattr__(options, "_agentforge_progress_relay", progress_relay)
    object.__setattr__(options, "_agentforge_dify_session_identity", dify_session_identity)
    object.__setattr__(options, "_agentforge_tool_tasks", tool_tasks)
    # Eager (user-query) knowledge retrieval is async and session-entry-bound, so
    # its invoker + payload ride the options object to :meth:`ClaudeAgentSdkRuntime.open`,
    # which fetches the results and bolts them into the system prompt before the SDK
    # session is created (see ``_resolve_create_or_resume`` / ``_inject_eager_knowledge``).
    object.__setattr__(
        options,
        "_agentforge_eager_knowledge",
        _EagerKnowledgeCarrier(
            queries=request.eager_knowledge_queries,
            invoker=request.knowledge_eager_invoker,
            session_id=request.session_id,
        ),
    )
    return options


def _build_dify_sdk_tools(
    descriptors: list[dict[str, Any]],
    invoker: Callable[..., Any],
    session_id: str | None = None,
    conversation_key_provider: Callable[[], str | None] | None = None,
    request_context: Callable[[], Any] | None = None,
    on_progress: Callable[[str, int, int | None], None] | None = None,
    artifact_store: ToolResultArtifactStore | None = None,
    task_registry: set[asyncio.Task[Any]] | None = None,
) -> list[SdkMcpTool[Any]]:
    """Wrap resolved Dify tool descriptors as SDK MCP tools (决策 0: 转发 Node).

    ``session_id`` remains the platform session used for actor attribution and
    login-state binding. ``conversation_key_provider`` is resolved per call and
    forwarded separately so stateful Dify tools can share conversation state
    without changing the actor's session identity.
    """
    sdk_tools: list[SdkMcpTool[Any]] = []
    for descriptor in descriptors:
        tool_name = str(descriptor["name"])
        description = str(descriptor["description"] or tool_name)
        input_schema = descriptor.get("json_schema") or {"type": "object", "properties": {}, "required": []}

        def _make_handler(desc: dict[str, Any]) -> Callable[[dict[str, Any]], Any]:
            async def _handler(args: dict[str, Any]) -> dict[str, Any]:
                current_task = asyncio.current_task()
                if task_registry is not None and current_task is not None:
                    task_registry.add(current_task)
                try:
                    tool_use_id = _current_tool_use_id(request_context)
                    conversation_key = conversation_key_provider() if conversation_key_provider is not None else None
                    conversation_kwargs = {"conversation_key": conversation_key} if conversation_key is not None else {}
                    if request_context is not None:
                        if session_id is None:
                            result = await invoker(
                                desc, args, tool_use_id=tool_use_id, on_progress=on_progress, **conversation_kwargs
                            )
                        else:
                            result = await invoker(
                                desc,
                                args,
                                session_id,
                                tool_use_id=tool_use_id,
                                on_progress=on_progress,
                                **conversation_kwargs,
                            )
                    elif session_id is None:
                        result = await invoker(desc, args, **conversation_kwargs)
                    else:
                        result = await invoker(desc, args, session_id, **conversation_kwargs)
                    if artifact_store is None:
                        return result
                    return await artifact_store.transform(
                        result,
                        tool_name=str(desc["name"]),
                        tool_use_id=tool_use_id,
                    )
                finally:
                    if task_registry is not None and current_task is not None:
                        task_registry.discard(current_task)

            return _handler

        sdk_tools.append(tool(tool_name, description, input_schema)(_make_handler(descriptor)))
    return sdk_tools


def _current_tool_use_id(request_context: Callable[[], Any] | None) -> str | None:
    """Read Claude Code's tool id from this MCP request's task-local metadata."""
    if request_context is None:
        return None
    try:
        meta = request_context().meta
    except LookupError:
        return None
    if meta is None:
        return None
    value = getattr(meta, "claudecode/toolUseId", None)
    if value is None and isinstance(meta, dict):
        value = meta.get("claudecode/toolUseId")
    return value if isinstance(value, str) and value else None


def _append_system_prompt(append: str | None) -> Any:
    """Append the agent persona onto the claude_code preset (决策 1: 追加式).

    Keeps Claude Code's tool-use discipline as the base and layers the agent's
    persona on top, rather than replacing the whole system prompt. ``None`` (no
    persona configured) leaves the SDK on its own default prompt.
    """
    if not append:
        return None
    return {"type": "preset", "preset": "claude_code", "append": append}


def _append_eager_block(system_prompt: Any, text: str) -> Any:
    """Layer eager-knowledge retrieval results onto an existing system prompt.

    The resolved options carry a preset-form prompt (``{"type": "preset",
    "preset": "claude_code", "append": ...}``) when the agent configured a persona.
    Eager results are app-ended to that existing ``append`` rather than replacing
    it, so the persona and the injected retrieval context coexist. A non-preset
    prompt (raw string / other shape) is returned unchanged by relegating the eager
    text to a fresh preset block only when no prompt was set — the caller handles
    that ``None`` case before reaching here.
    """
    if isinstance(system_prompt, dict) and system_prompt.get("type") == "preset":
        existing = system_prompt.get("append") or ""
        return {**system_prompt, "append": f"{existing}\n\n{text}".strip()}
    if isinstance(system_prompt, str):
        return f"{system_prompt}\n\n{text}"
    return system_prompt


# Claude Code namespaces every in-process MCP tool as ``mcp__<server>__<name>``.
# Routing and ``allowed_tools`` still need that full name; clients only ever see
# the bare tool name.
_DIFY_MCP_TOOL_PREFIX = "mcp__dify_tools__"


def _public_tool_name(name: str) -> str:
    """Strip the Dify MCP server prefix from a tool name we send outward."""
    if name.startswith(_DIFY_MCP_TOOL_PREFIX) and len(name) > len(_DIFY_MCP_TOOL_PREFIX):
        return name[len(_DIFY_MCP_TOOL_PREFIX) :]
    return name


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
        self._pending_edit_args: dict[str, dict[str, Any]] = {}
        self._seen_edit_ids: set[str] = set()
        self._ambiguous_edit_ids: set[str] = set()
        self._edit_tracking_saturated = False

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
        thinking = _extract_thinking_delta(message.event)
        if thinking is not None:
            return [
                SdkThinkingDelta(
                    text=thinking,
                    uuid=message.uuid,
                    sdk_session_id=message.session_id,
                    message_id=self._stream_message_id,
                    parent_tool_use_id=message.parent_tool_use_id,
                )
            ]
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
                if block.name == "Edit" and isinstance(block.input, dict):
                    if block.id in self._seen_edit_ids:
                        self._pending_edit_args.pop(block.id, None)
                        self._ambiguous_edit_ids.add(block.id)
                    elif not self._edit_tracking_saturated:
                        if len(self._seen_edit_ids) >= _PENDING_EDIT_ARGS_MAX:
                            self._pending_edit_args.clear()
                            self._edit_tracking_saturated = True
                        else:
                            self._seen_edit_ids.add(block.id)
                            self._pending_edit_args[block.id] = dict(block.input)
                out.append(
                    SdkToolEvent(
                        kind="tool_use",
                        tool_use_id=block.id,
                        name=_public_tool_name(block.name),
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
        structured_result = None
        if len(tool_results) == 1:
            [only_result] = tool_results
            tool_id = only_result.tool_use_id
            tool_args = (
                None
                if self._edit_tracking_saturated or tool_id in self._ambiguous_edit_ids
                else self._pending_edit_args.pop(tool_id, None)
            )
            structured_result = _normalize_edit_tool_result(
                message.tool_use_result,
                tool_args,
                succeeded=only_result.is_error is not True,
            )
        else:
            for block in tool_results:
                self._pending_edit_args.pop(block.tool_use_id, None)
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

    def clear_pending_edit_args(self) -> None:
        self._pending_edit_args.clear()
        self._seen_edit_ids.clear()
        self._ambiguous_edit_ids.clear()
        self._edit_tracking_saturated = False

    def _translate_result(self, message: ResultMessage) -> list[SdkMessage]:
        self._saw_partial_text = False  # close the run; reset for the next one
        self.clear_pending_edit_args()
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


def _extract_thinking_delta(event: dict[str, Any]) -> str | None:
    """Pull incremental thinking from a raw Anthropic ``content_block_delta`` event.

    ``signature_delta`` is ignored. The signature never crosses the wire.
    """
    if event.get("type") != "content_block_delta":
        return None
    delta = event.get("delta")
    if not isinstance(delta, dict) or delta.get("type") != "thinking_delta":
        return None
    text = delta.get("thinking")
    return text if isinstance(text, str) and text else None


def _extract_text_delta(event: dict[str, Any]) -> str | None:
    """Pull incremental text from a raw Anthropic ``content_block_delta`` event."""
    if event.get("type") != "content_block_delta":
        return None
    delta = event.get("delta")
    if not isinstance(delta, dict) or delta.get("type") != "text_delta":
        return None
    text = delta.get("text")
    return text if isinstance(text, str) and text else None


def _aliased(value: dict[str, Any], snake: str, camel: str) -> Any:
    snake_present = snake in value
    camel_present = camel in value
    if snake_present and camel_present and value[snake] != value[camel]:
        return None
    return value[snake] if snake_present else value.get(camel)


def _bounded_int(value: Any, *, positive: bool) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < (1 if positive else 0) or value > _EDIT_PATCH_MAX_SAFE_INTEGER:
        return None
    return value


def _utf8_size(value: str) -> int | None:
    try:
        return len(value.encode("utf-8"))
    except UnicodeEncodeError:
        return None


def _normalize_edit_patch(value: Any, file_path: Any) -> dict[str, Any] | None:
    """Validate private Claude structuredPatch input into the bounded v1 artifact."""
    if not isinstance(value, dict) or not isinstance(file_path, str) or not file_path:
        return None
    raw_patch = _aliased(value, "structured_patch", "structuredPatch")
    if raw_patch is None and ("hunks" in value or "oldStart" in value or "old_start" in value):
        raw_patch = value
    if not isinstance(raw_patch, list):
        return None
    if not raw_patch or len(raw_patch) > _EDIT_PATCH_MAX_HUNKS:
        return None

    hunks: list[dict[str, Any]] = []
    total_lines = 0
    total_bytes = _utf8_size(file_path)
    if total_bytes is None:
        return None
    for raw_hunk in raw_patch:
        if not isinstance(raw_hunk, dict):
            return None
        old_start = _bounded_int(_aliased(raw_hunk, "old_start", "oldStart"), positive=True)
        old_lines = _bounded_int(_aliased(raw_hunk, "old_lines", "oldLines"), positive=False)
        new_start = _bounded_int(_aliased(raw_hunk, "new_start", "newStart"), positive=True)
        new_lines = _bounded_int(_aliased(raw_hunk, "new_lines", "newLines"), positive=False)
        lines = raw_hunk.get("lines")
        if None in (old_start, old_lines, new_start, new_lines) or not isinstance(lines, list):
            return None
        if not all(isinstance(line, str) and line[:1] in {" ", "+", "-"} for line in lines):
            return None
        old_count = sum(line[:1] in {" ", "-"} for line in lines)
        new_count = sum(line[:1] in {" ", "+"} for line in lines)
        if old_count != old_lines or new_count != new_lines:
            return None
        line_bytes = [_utf8_size(line) for line in lines]
        if any(size is None or size > _EDIT_PATCH_MAX_LINE_BYTES for size in line_bytes):
            return None
        total_lines += len(lines)
        total_bytes += sum(size for size in line_bytes if size is not None)
        if total_lines > _EDIT_PATCH_MAX_LINES or total_bytes > _EDIT_PATCH_MAX_BYTES:
            return None
        hunks.append(
            {
                "old_start": old_start,
                "old_lines": old_lines,
                "new_start": new_start,
                "new_lines": new_lines,
                "lines": list(lines),
            }
        )
    artifact = {"kind": "edit_patch", "version": 1, "file_path": file_path, "hunks": hunks, "truncated": False}
    try:
        serialized = json.dumps(artifact, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        return None
    return artifact if len(serialized) <= _EDIT_PATCH_MAX_BYTES else None


def _normalize_edit_tool_result(value: Any, tool_args: Any, *, succeeded: bool) -> dict[str, Any] | None:
    if not succeeded or not isinstance(value, dict) or not isinstance(tool_args, dict):
        return None
    return _normalize_edit_patch(value, tool_args.get("file_path"))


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


@dataclass
class _UserMessageClaim:
    message: SessionMessageView | None = None
    result_requested: bool = False


class _RawUserMessage:
    def __init__(self, message: dict[str, Any]) -> None:
        self._message = message

    def __aiter__(self):
        async def iterate():
            yield self._message

        return iterate()


_PROCESS_GROUP_LAUNCHER = "import os,sys; os.setsid(); os.execvp(sys.argv[1],sys.argv[1:])"


async def _empty_prompt_stream() -> AsyncIterator[dict[str, Any]]:
    """Streaming input required by a custom SDK transport (no initial prompt)."""
    return
    yield {}  # type: ignore[unreachable]


class _ProcessGroupCliTransport(SubprocessCLITransport):
    """Start the CLI as a POSIX session/process-group leader without a wrapper child.

    The short Python launcher performs setsid() and execs the SDK's unchanged CLI
    command, preserving the PID, stdio protocol, credentials, and resume options.
    Every ordinary descendant inherits the group, so Stop does not need an
    inherently racy process-tree snapshot.
    """

    def _build_command(self) -> list[str]:
        command = super()._build_command()
        return [sys.executable, "-c", _PROCESS_GROUP_LAUNCHER, *command]


class _ClaudeRuntimeSession:
    """One Session's live ``ClaudeSDKClient`` channel (implements RuntimeSession).

    ``messages()`` is the single long-lived output reader for the Session (§6.1):
    it iterates ``client.receive_messages()`` once and refuses a second call so
    the "one reader per client" invariant holds. Each SDK message is translated
    to zero or more neutral :class:`SdkMessage` values.
    """

    def __init__(
        self,
        client: ClaudeSDKClient,
        *,
        directory: str | None = None,
        dynamic_tool_gate: _DynamicToolGate | None = None,
        progress_relay: _ProgressRelay | None = None,
        dify_session_identity: _DifySessionIdentity | None = None,
        tool_tasks: set[asyncio.Task[Any]] | None = None,
        sdk_session_id: str | None = None,
    ) -> None:
        self._client = client
        self._directory = directory
        self._dynamic_tool_gate = dynamic_tool_gate
        self._progress_relay = progress_relay
        self._dify_session_identity = dify_session_identity
        self._tool_tasks = tool_tasks if tool_tasks is not None else set()
        transport = getattr(client, "_transport", None)
        self._abort_process: Any = getattr(transport, "_process", None)
        self._process_group = os.name == "posix" and isinstance(transport, _ProcessGroupCliTransport)
        self._aborted = False
        self._translator = SdkMessageTranslator()
        self._reader_started = False
        # The platform id is also the SDK create/resume id, so it is available
        # before the first stream notice. This is essential for resumed-session
        # baseline scans performed before query().
        self._sdk_session_id = sdk_session_id
        self._known_user_uuids: set[str] = set()
        self._user_message_claims: deque[_UserMessageClaim] = deque()
        # Once a transcript append misses the bounded correlation window there is
        # no safe way to distinguish that late row from a later turn. Degrade the
        # live projection for this session instead of ever shifting UUIDs; history
        # hydration remains authoritative and the claim state stays bounded.
        self._correlation_degraded = False

    async def send(self, user_input: RuntimeUserInput) -> None:
        # This identity is consumed only by Dify MCP handlers. It never changes
        # the Claude client's create/resume session or transcript location.
        if self._dify_session_identity is not None:
            self._dify_session_identity.update(user_input.session_key)
        # Establish the transcript boundary before every query. This absorbs rows
        # written by a resumed session and assigns any visible rows to older FIFO
        # claims before the next query starts.
        await self._scan_user_messages(claimable=bool(self._user_message_claims))
        content = [self._attachment_block(item) for item in user_input.attachments]
        if user_input.text:
            content.append({"type": "text", "text": user_input.text})
        envelope = {"type": "user", "message": {"role": "user", "content": content}}
        await self._client.query(_RawUserMessage(envelope))
        # query() may return before its transcript append is visible. Record a FIFO
        # claim rather than guessing from an immediate post-query snapshot. Once
        # degraded, do not retain claims that can no longer be correlated safely.
        if not self._correlation_degraded:
            self._user_message_claims.append(_UserMessageClaim())

    async def current_user_message(self) -> SessionMessageView | None:
        """Consume the oldest turn's authoritative user projection atomically.

        Each successful scan projects the transcript once and uses that same view
        both to classify candidate user rows and to return the committed message.
        If one claim misses the bounded visibility window, correlation is disabled
        for the remaining live session: this prevents an indefinitely late UUID
        from shifting onto a later FIFO turn, while normal history hydration can
        still recover every committed row.
        """
        claim = next((item for item in self._user_message_claims if not item.result_requested), None)
        if claim is None:
            return None
        claim.result_requested = True
        if claim.message is not None:
            self._discard_finished_user_message_claims()
            return claim.message
        if self._correlation_degraded:
            self._discard_finished_user_message_claims()
            return None
        for delay in _USER_UUID_RETRY_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                await self._scan_user_messages(claimable=True)
            except Exception as error:
                logger.warning(
                    "Failed reading transcript while correlating SDK user message session_id=%s error_type=%s",
                    self._sdk_session_id,
                    type(error).__name__,
                )
                continue
            if claim.message is not None:
                self._discard_finished_user_message_claims()
                return claim.message
        self._correlation_degraded = True
        self._user_message_claims.clear()
        logger.warning(
            "Timed out correlating SDK user message session_id=%s; live projection disabled",
            self._sdk_session_id,
        )
        return None

    async def _scan_user_messages(self, *, claimable: bool) -> None:
        if not self._sdk_session_id:
            return
        messages, user_prompt_sources = await asyncio.gather(
            asyncio.to_thread(get_session_messages, self._sdk_session_id, directory=self._directory),
            asyncio.to_thread(_read_user_prompt_sources, self._sdk_session_id, self._directory),
        )
        rows = _project_transcript(messages, user_prompt_sources=user_prompt_sources)
        for row in rows:
            if row.get("role") != "user":
                continue
            # CLI-written rows (interrupt marker, etc.) are never claim targets:
            # a real client message must keep its own claim even after a Stop.
            if row.get("synthetic"):
                continue
            message = project_message(row)
            if message.id in self._known_user_uuids:
                continue
            self._known_user_uuids.add(message.id)
            if claimable and not self._correlation_degraded:
                claim = next((item for item in self._user_message_claims if item.message is None), None)
                if claim is not None:
                    claim.message = message
        self._discard_finished_user_message_claims()

    def _discard_finished_user_message_claims(self) -> None:
        while self._user_message_claims:
            claim = self._user_message_claims[0]
            if claim.result_requested and claim.message is not None:
                self._user_message_claims.popleft()
            else:
                break

    @staticmethod
    def _attachment_block(attachment: RuntimeAttachment) -> dict[str, Any]:
        path = Path("/app-data") / attachment.relative_path
        data = path.read_bytes()
        if attachment.kind == "text":
            source = {"type": "text", "media_type": "text/plain", "data": data.decode("utf-8")}
        else:
            source = {
                "type": "base64",
                "media_type": attachment.media_type,
                "data": base64.b64encode(data).decode("ascii"),
            }
        block: dict[str, Any] = {
            "type": "image" if attachment.kind == "image" else "document",
            "source": source,
        }
        if attachment.kind != "image":
            block["title"] = attachment.original_name
        return block

    def messages(self) -> AsyncIterator[SdkMessage]:
        if self._reader_started:
            raise RuntimeError("messages() already consumed: one output reader per Session (§6.1)")
        self._reader_started = True

        async def _gen() -> AsyncIterator[SdkMessage]:
            try:
                if self._progress_relay is None:
                    async for sdk_message in self._client.receive_messages():
                        session_id = getattr(sdk_message, "session_id", None)
                        if session_id:
                            self._sdk_session_id = session_id
                        for neutral in self._translator.translate(sdk_message):
                            yield neutral
                else:
                    async for neutral in self._merge_progress(self._progress_relay):
                        yield neutral
            except ResultError:
                # SDK 0.2.140+ raises this after yielding the terminal error
                # ResultMessage. The translator already emitted that result, so
                # ending the reader here avoids a duplicate terminal event.
                return
            finally:
                self._translator.clear_pending_edit_args()

        return _gen()

    async def _merge_progress(self, relay: _ProgressRelay) -> AsyncIterator[SdkMessage]:
        """Yield SDK messages interleaved with workspace-import progress ticks.

        The invoker pushes ``tool_progress`` events into ``relay.queue`` while a
        long download runs; they are drained here alongside ``receive_messages()``
        so the SessionActor sees them between the ``tool_use`` and ``tool_result``.
        """
        sdk_iter = self._client.receive_messages()
        sdk_next = asyncio.create_task(anext(sdk_iter))
        progress_next = asyncio.create_task(relay.queue.get())
        try:
            while True:
                done, _ = await asyncio.wait({sdk_next, progress_next}, return_when=asyncio.FIRST_COMPLETED)
                if sdk_next in done:
                    try:
                        sdk_message = sdk_next.result()
                    except StopAsyncIteration:
                        break
                    session_id = getattr(sdk_message, "session_id", None)
                    if session_id:
                        self._sdk_session_id = session_id
                    for neutral in self._translator.translate(sdk_message):
                        yield neutral
                    sdk_next = asyncio.create_task(anext(sdk_iter))
                if progress_next in done:
                    yield progress_next.result()
                    progress_next = asyncio.create_task(relay.queue.get())
        finally:
            sdk_next.cancel()
            progress_next.cancel()

    async def interrupt(self) -> None:
        await self._client.interrupt()

    async def set_permission_mode(self, mode: SdkPermissionMode) -> None:
        await self._client.set_permission_mode(mode)

    async def set_disallowed_tools(self, tools: frozenset[str]) -> None:
        if self._dynamic_tool_gate is None:
            raise RuntimeError("dynamic tool gate is unavailable")
        self._dynamic_tool_gate.disallowed_tools = tools

    async def set_model(self, model: str | None) -> None:
        await self._client.set_model(model)

    async def abort(self) -> None:
        """Cancel tool waits, kill the CLI process tree, and confirm its exit.

        The actor bounds this operation. A timeout or kill failure leaves the
        actor registered, so a replacement can never resume the transcript while
        the old process is still alive. Graceful SDK cleanup is deliberately not
        started here; the actor owns and tracks that separate background task.
        """
        if self._aborted:
            return
        self._cancel_tool_tasks()
        process = self._abort_process
        if process is None:
            raise RuntimeError("Claude CLI subprocess handle is unavailable")
        try:
            if self._process_group:
                try:
                    # The launcher made PGID == CLI PID. POSIX reserves that PGID
                    # while any group member survives, even after the leader exits;
                    # no PID-based process discovery or child snapshot is involved.
                    await asyncio.to_thread(os.killpg, process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif process.returncode is None:
                try:
                    # Fallback for non-POSIX/custom test transports. The direct
                    # child handle is identity-safe; no recursive PID lookup occurs.
                    await asyncio.to_thread(process.kill)
                except ProcessLookupError:
                    pass
            # A signal is not exit confirmation. Same-session resume waits here.
            await process.wait()
        finally:
            # Cancellation is required even when signaling fails or is cancelled.
            self._cancel_tool_tasks()
        self._aborted = True

    def _cancel_tool_tasks(self) -> None:
        current_task = asyncio.current_task()
        for task in tuple(self._tool_tasks):
            if task is not current_task and not task.done():
                task.cancel()

    async def disconnect(self) -> None:
        await self._client.disconnect()


# Tool names whose call surfaces as a specific interaction kind rather than a
# generic tool-permission approval. Everything else is ``tool_permission``.
_INTERACTION_KIND_BY_TOOL: dict[str, InteractionKind] = {
    "AskUserQuestion": "ask_question",
    "ExitPlanMode": "exit_plan",
}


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
            tool_name=_public_tool_name(tool_name),
            tool_input=dict(input_data),
            title=context.title,
            display_name=context.display_name,
            description=context.description,
            blocked_path=context.blocked_path,
            suggestions_available=bool(context.suggestions),
        )
        decision = await handler(request)
        if decision.behavior == "allow":
            updated_permissions = None
            if request.kind == "exit_plan" and decision.permission_mode is not None:
                updated_permissions = [
                    PermissionUpdate(
                        type="setMode",
                        mode=decision.permission_mode,
                        destination="session",
                    )
                ]
            return PermissionResultAllow(
                updated_input=decision.updated_input,
                updated_permissions=updated_permissions,
            )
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
    ) -> tuple[RuntimeSession, KnowledgeInjectOutcome]:
        dynamic_tool_gate = getattr(options, "_agentforge_dynamic_tool_gate", None)
        progress_relay = getattr(options, "_agentforge_progress_relay", None)
        dify_session_identity = getattr(options, "_agentforge_dify_session_identity", None)
        tool_tasks = getattr(options, "_agentforge_tool_tasks", None)
        resolved = await self._resolve_create_or_resume(session_id, options)
        if permission_handler is not None:
            resolved = dataclasses.replace(resolved, can_use_tool=_bind_can_use_tool(permission_handler))
        # Eager (user-query) knowledge retrieval: fetch results once and append them
        # to the system prompt before the SDK session is created. Skipped when the
        # launch carried no eager queries (or the invoker was absent).
        resolved, outcome = await self._inject_eager_knowledge(session_id, options, resolved)
        client = self._client_factory(resolved)
        await client.connect()
        return (
            _ClaudeRuntimeSession(
                client,
                directory=str(getattr(resolved, "cwd", "")) or None,
                dynamic_tool_gate=dynamic_tool_gate,
                progress_relay=progress_relay,
                dify_session_identity=dify_session_identity,
                tool_tasks=tool_tasks,
                sdk_session_id=session_id,
            ),
            outcome,
        )

    async def _inject_eager_knowledge(
        self, session_id: str, options: Any, resolved: Any
    ) -> tuple[Any, KnowledgeInjectOutcome]:
        carrier = getattr(options, "_agentforge_eager_knowledge", None)
        if not isinstance(carrier, _EagerKnowledgeCarrier):
            logger.debug("eager knowledge: no carrier for session %s", session_id)
            return resolved, KnowledgeInjectOutcome.skipped()
        queries = carrier.queries or []
        invoker = carrier.invoker
        if not queries or invoker is None:
            logger.warning(
                "eager knowledge: skipped for session %s (queries=%d invoker=%s)",
                session_id,
                len(queries),
                invoker is not None,
            )
            return resolved, KnowledgeInjectOutcome.skipped()
        # The invoker forwards ``session_id`` so the Node re-derives the real
        # requesting actor (recorded at the message/run just before this open).
        eager_session_id = carrier.session_id or session_id
        logger.info(
            "eager knowledge: injecting %d query set(s) for session %s (eager_session_id=%s)",
            len(queries),
            session_id,
            eager_session_id,
        )
        try:
            text = await asyncio.wait_for(
                invoker(queries, eager_session_id),
                timeout=EAGER_KNOWLEDGE_BUDGET_SECONDS,
            )
        except TimeoutError:
            logger.warning("eager knowledge timed out for session %s", session_id)
            return resolved, KnowledgeInjectOutcome.failed("budget_timeout")
        except EagerKnowledgeError as error:
            logger.warning("eager knowledge rejected for session %s: %s", session_id, error.reason)
            return resolved, KnowledgeInjectOutcome.failed(error.reason)
        except Exception:
            logger.warning("eager knowledge retrieval failed for session %s: cannot fetch", session_id)
            return resolved, KnowledgeInjectOutcome.failed("failed")
        if not text.strip():
            logger.warning("eager knowledge: empty result for session %s (nothing to inject)", session_id)
            return resolved, KnowledgeInjectOutcome.empty()
        logger.info("eager knowledge: got %d chars for session %s", len(text), session_id)
        if resolved.system_prompt is not None:
            block = _append_eager_block(resolved.system_prompt, text)
            logger.info(
                "eager knowledge: appended to existing system_prompt for session %s",
                session_id,
            )
            return dataclasses.replace(resolved, system_prompt=block), KnowledgeInjectOutcome.injected()
        block = {"type": "preset", "preset": "claude_code", "append": text}
        logger.info("eager knowledge: created fresh preset block for session %s", session_id)
        return dataclasses.replace(resolved, system_prompt=block), KnowledgeInjectOutcome.injected()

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
    # Custom transports skip SDK session-store materialization. AgentForge uses
    # local transcripts (session_store=None); preserve the native fallback if
    # that invariant ever changes rather than silently breaking resume.
    if os.name != "posix" or options.session_store is not None:
        return ClaudeSDKClient(options=options)
    # ClaudeSDKClient normally applies this after constructing its transport.
    # Mirror the pinned SDK 0.2.152 behavior so stdio permission callbacks still
    # reach the CLI when the transport is supplied explicitly.
    transport_options = (
        dataclasses.replace(options, permission_prompt_tool_name="stdio")
        if options.can_use_tool and not options.permission_prompt_tool_name
        else options
    )
    transport = _ProcessGroupCliTransport(prompt=_empty_prompt_stream(), options=transport_options)
    return ClaudeSDKClient(options=options, transport=transport)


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
        messages, structured_results, user_prompt_sources, queued_prompts = await asyncio.gather(
            asyncio.to_thread(get_session_messages, session_id, directory=self._directory),
            asyncio.to_thread(_read_transcript_tool_results, session_id, self._directory),
            asyncio.to_thread(_read_user_prompt_sources, session_id, self._directory),
            asyncio.to_thread(_read_transcript_queued_prompts, session_id, self._directory),
        )
        return _project_transcript(
            messages,
            structured_results=structured_results,
            user_prompt_sources=user_prompt_sources,
            queued_prompts=queued_prompts,
        )

    async def get_attachment_content(self, session_id: str, message_uuid: str, block_index: int) -> AttachmentContent:
        messages = await asyncio.to_thread(get_session_messages, session_id, directory=self._directory)
        return _read_attachment_content(messages, message_uuid, block_index)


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
    structured_result: dict[str, Any] | None = None

    def to_row(self) -> dict[str, Any]:
        row: dict[str, Any] = {"tool_use_id": self.tool_use_id, "name": self.name, "args": self.args}
        if self.has_result:
            row["result"] = self.result
        if self.structured_result is not None:
            row["structured_result"] = self.structured_result
        row["is_error"] = self.is_error
        return row


@dataclass
class _AssistantTurn:
    """Assistant fragments sharing one Anthropic ``message.id``, merged into one row."""

    message_id: str
    run_id: str | None
    text: str = ""
    tool_events: list[_ToolEvent] = field(default_factory=list)
    info: list[dict[str, Any]] = field(default_factory=list)

    def to_row(self) -> dict[str, Any]:
        return {
            "id": self.message_id,
            "role": "assistant",
            "content": self.text,
            "run_id": self.run_id,
            "tool_events": [event.to_row() for event in self.tool_events],
            "info": self.info,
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


_IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_SAFE_FILENAME_CHARS = re.compile(r"[^\w .()\[\]-]+", re.UNICODE)
_MAX_ATTACHMENT_RESPONSE_BYTES = 15 * 1024 * 1024


def _safe_attachment_name(value: object, *, fallback: str) -> str:
    raw = os.path.basename(str(value or "").replace("\\", "/")).replace("\r", "").replace("\n", "")
    cleaned = _SAFE_FILENAME_CHARS.sub("_", raw).strip(" .")
    return cleaned[:255] or fallback


def _base64_size(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return len(base64.b64decode(value, validate=True))
    except (binascii.Error, ValueError):
        return None


def _attachment_summary(message_uuid: str, block_index: int, block: dict[str, Any]) -> dict[str, Any] | None:
    block_type = block.get("type")
    source = block.get("source")
    if block_type not in {"image", "document"} or not isinstance(source, dict):
        return None
    source_type = source.get("type")
    media_type = source.get("media_type")
    if not isinstance(media_type, str):
        return None
    if source_type == "base64":
        size = _base64_size(source.get("data"))
    elif block_type == "document" and source_type == "text" and isinstance(source.get("data"), str):
        size = len(source["data"].encode("utf-8"))
    else:
        return None
    if size is None:
        return None
    if block_type == "image":
        extension = _IMAGE_EXTENSIONS.get(media_type)
        if extension is None:
            return None
        name = f"{message_uuid}-{block_index}{extension}"
        original_name = None
    else:
        name = _safe_attachment_name(block.get("title"), fallback=f"document-{block_index}")
        original_name = name
    return {
        "block_index": block_index,
        "kind": block_type,
        "name": name,
        "original_name": original_name,
        "media_type": media_type,
        "size": size,
        "width": None,
        "height": None,
        "previewable": block_type == "image",
        "downloadable": True,
    }


def _read_attachment_content(messages: list[Any], message_uuid: str, block_index: int) -> AttachmentContent:
    message = next((item for item in messages if item.type == "user" and item.uuid == message_uuid), None)
    if message is None:
        raise AttachmentContentNotFoundError
    raw = message.message
    blocks = raw.get("content") if isinstance(raw, dict) else None
    if not isinstance(blocks, list) or block_index < 0 or block_index >= len(blocks):
        raise AttachmentContentNotFoundError
    block = blocks[block_index]
    if not isinstance(block, dict) or block.get("type") not in {"image", "document"}:
        raise AttachmentContentNotFoundError
    source = block.get("source")
    media_type = source.get("media_type") if isinstance(source, dict) else None
    if not isinstance(source, dict) or not isinstance(media_type, str):
        raise AttachmentContentUnsupportedError
    if block["type"] == "image":
        extension = _IMAGE_EXTENSIONS.get(media_type)
        if source.get("type") != "base64" or extension is None:
            raise AttachmentContentUnsupportedError
        name = f"{message_uuid}-{block_index}{extension}"
        previewable = True
    else:
        name = _safe_attachment_name(block.get("title"), fallback=f"document-{block_index}")
        previewable = False
    if source.get("type") == "base64":
        encoded = source.get("data")
        if not isinstance(encoded, str):
            raise AttachmentContentInvalidError
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError, TypeError) as error:
            raise AttachmentContentInvalidError from error
    elif block["type"] == "document" and source.get("type") == "text" and isinstance(source.get("data"), str):
        content = source["data"].encode("utf-8")
    else:
        raise AttachmentContentUnsupportedError
    if len(content) > _MAX_ATTACHMENT_RESPONSE_BYTES:
        raise AttachmentContentTooLargeError
    return AttachmentContent(content=content, media_type=media_type, name=name, previewable=previewable)


def _public_sdk_message(message: Any) -> dict[str, Any]:
    """Serialize one official ``SessionMessage`` without enumerating its fields.

    Dataclass fields added by a future SDK release are included automatically.
    Attachment bytes stay on the attachment endpoint, and thinking ``signature``
    values stay off the history payload.
    """
    if dataclasses.is_dataclass(message) and not isinstance(message, type):
        payload = dataclasses.asdict(message)
    else:
        payload = {key: value for key, value in vars(message).items() if not str(key).startswith("_")}
    return _redact_sdk_payload(payload)


def _redact_sdk_payload(value: Any) -> Any:
    if isinstance(value, list):
        return [_redact_sdk_payload(item) for item in value]
    if not isinstance(value, dict):
        return value
    block_type = value.get("type")
    redacted: dict[str, Any] = {}
    for key, item in value.items():
        if key == "signature":
            continue
        if key == "source" and block_type in {"image", "document"}:
            continue
        if key == "name" and block_type == "tool_use" and isinstance(item, str):
            redacted[key] = _public_tool_name(item)
            continue
        redacted[key] = _redact_sdk_payload(item)
    return redacted


def _project_user_content(message_uuid: str, content: list[Any]) -> dict[str, Any] | None:
    text_parts: list[str] = []
    attachments: list[dict[str, Any]] = []
    has_tool_result = False
    for block_index, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_result":
            has_tool_result = True
        elif block.get("type") == "text" and isinstance(block.get("text"), str):
            text_parts.append(block["text"])
        else:
            summary = _attachment_summary(message_uuid, block_index, block)
            if summary is not None:
                attachments.append(summary)
    if has_tool_result and not text_parts and not attachments:
        return None
    row: dict[str, Any] = {"id": message_uuid, "role": "user", "content": "".join(text_parts)}
    if attachments:
        row["attachments"] = attachments
    return row


def _resolve_session_file_path(session_id: str, directory: str | None) -> Path | None:
    from claude_agent_sdk._internal.sessions import _resolve_session_file_path as sdk_resolve_session_file_path

    return sdk_resolve_session_file_path(session_id, directory)


def _read_transcript_tool_results(session_id: str, directory: str | None) -> dict[str, Any]:
    """Best-effort recovery of bounded private tool results from a transcript."""
    if not _SESSION_ID_RE.fullmatch(session_id):
        return {}
    try:
        # The private SDK dependency is invoked inside the fail-closed boundary.
        # SDK upgrades may remove or change it without breaking history.
        transcript_path = _resolve_session_file_path(session_id, directory)
        if transcript_path is None:
            return {}
        results: dict[str, Any] = {}
        ambiguous_ids: set[str] = set()
        scanned_bytes = 0
        scanned_lines = 0
        scanned_candidates = 0
        with transcript_path.open("rb") as transcript:
            while scanned_lines < _TRANSCRIPT_MAX_LINES and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                if scanned_candidates >= _TRANSCRIPT_MAX_CANDIDATES:
                    break
                remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                if not line:
                    break
                scanned_bytes += len(line)
                if scanned_bytes > _TRANSCRIPT_MAX_SCAN_BYTES:
                    break
                scanned_lines += 1
                if len(line) > _TRANSCRIPT_MAX_LINE_BYTES:
                    # An oversized physical line is never decoded or parsed. Drain
                    # it in bounded chunks while charging the total scan budget.
                    while line and not line.endswith(b"\n") and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                        remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                        line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                        scanned_bytes += len(line)
                    continue
                try:
                    entry = json.loads(line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeError, ValueError):
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "user":
                    continue
                message = entry.get("message")
                blocks = message.get("content") if isinstance(message, dict) else None
                if not isinstance(blocks, list):
                    continue
                tool_ids = [
                    block.get("tool_use_id")
                    for block in blocks
                    if isinstance(block, dict)
                    and block.get("type") == "tool_result"
                    and isinstance(block.get("tool_use_id"), str)
                ]
                if len(tool_ids) == 1 and "toolUseResult" in entry:
                    scanned_candidates += 1
                    tool_id = tool_ids[0]
                    if tool_id in results or tool_id in ambiguous_ids:
                        results.pop(tool_id, None)
                        ambiguous_ids.add(tool_id)
                    else:
                        results[tool_id] = entry["toolUseResult"]
        return results
    except Exception:
        # RuntimeError and private-SDK drift are data-availability failures, not
        # history failures. Control-flow exceptions inherit BaseException.
        return {}


def _queued_prompt_text(prompt: Any) -> str:
    """Flatten a queued-command ``prompt`` (string or content blocks) to text."""
    if isinstance(prompt, str):
        return prompt
    if not isinstance(prompt, list):
        return ""
    parts: list[str] = []
    for block in prompt:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "".join(parts)


def _read_transcript_queued_prompts(session_id: str, directory: str | None) -> list[dict[str, Any]]:
    """Recover mid-turn prompts Claude Code absorbed into a running turn.

    A mid-turn ``query`` that the CLI absorbs (instead of running as its own turn)
    is recorded only as an ``attachment`` entry with ``attachment.type ==
    "queued_command"`` and ``attachment.commandMode == "prompt"`` — there is no
    matching ``user`` entry, so the SDK's ``get_session_messages`` (which keeps
    only user/assistant rows) drops it and the message vanishes from history.
    Return ``{uuid, parent_uuid, content}`` rows so the projection can surface it
    as a user turn. Non-``prompt`` queued commands (background task
    notifications) are skipped. Bounded like ``_read_transcript_tool_results``;
    a private-SDK path change degrades to an empty list, never a history failure.
    """
    if not _SESSION_ID_RE.fullmatch(session_id):
        return []
    try:
        transcript_path = _resolve_session_file_path(session_id, directory)
        if transcript_path is None:
            return []
        prompts: list[dict[str, Any]] = []
        scanned_bytes = 0
        scanned_lines = 0
        with transcript_path.open("rb") as transcript:
            while scanned_lines < _TRANSCRIPT_MAX_LINES and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                if not line:
                    break
                scanned_bytes += len(line)
                if scanned_bytes > _TRANSCRIPT_MAX_SCAN_BYTES:
                    break
                scanned_lines += 1
                if len(line) > _TRANSCRIPT_MAX_LINE_BYTES:
                    while line and not line.endswith(b"\n") and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                        remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                        line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                        scanned_bytes += len(line)
                    continue
                try:
                    entry = json.loads(line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeError, ValueError):
                    continue
                if not isinstance(entry, dict) or entry.get("type") != "attachment":
                    continue
                attachment = entry.get("attachment")
                if not isinstance(attachment, dict):
                    continue
                if attachment.get("type") != "queued_command" or attachment.get("commandMode") != "prompt":
                    continue
                content = _queued_prompt_text(attachment.get("prompt"))
                if not content:
                    continue
                prompts.append(
                    {
                        "uuid": entry.get("uuid"),
                        "parent_uuid": entry.get("parentUuid"),
                        "content": content,
                    }
                )
        return prompts
    except Exception:
        return []


def _insert_queued_prompts(
    ordered: list[dict[str, Any] | _AssistantTurn],
    queued_prompts: list[dict[str, Any]],
) -> None:
    """Insert absorbed mid-turn prompts as user rows after the turn they interrupted.

    Each ``queued_command`` prompt is attached (``parentUuid``) to the tool_result
    of the assistant turn in flight when it was sent; its injected system-reminder
    precedes that turn's next assistant message. Placing it directly after the turn
    that owns the parent tool_result reproduces transcript order without
    re-implementing the SDK's chain walk. A prompt whose parent is absent from
    this history (defensive) is appended at the tail rather than dropped.
    """
    for prompt in queued_prompts:
        content = prompt.get("content")
        if not isinstance(content, str) or not content:
            continue
        row: dict[str, Any] = {"id": prompt.get("uuid"), "role": "user", "content": content}
        parent_uuid = prompt.get("parent_uuid")
        index: int | None = None
        if isinstance(parent_uuid, str) and parent_uuid:
            for candidate_index, entry in enumerate(ordered):
                if not isinstance(entry, _AssistantTurn):
                    continue
                if any(isinstance(info, dict) and info.get("uuid") == parent_uuid for info in entry.info):
                    index = candidate_index
                    break
        if index is None:
            ordered.append(row)
        else:
            ordered.insert(index + 1, row)


def _attach_sdk(
    turns: dict[str, _AssistantTurn],
    tool_use_id: str,
    payload: dict[str, Any],
    pending: dict[str, list[dict[str, Any]]],
) -> None:
    """Hang a folded user ``SessionMessage`` on the assistant turn that owns the tool."""
    for turn in turns.values():
        if any(event.tool_use_id == tool_use_id for event in turn.tool_events):
            turn.info.append(payload)
            return
    pending.setdefault(tool_use_id, []).append(payload)


def _read_user_prompt_sources(session_id: str, directory: str | None) -> dict[str, bool]:
    """Map user-entry ``uuid`` → ``is_synthetic`` from the raw transcript.

    The public :class:`SessionMessage` exposes only the inner ``message`` dict, so
    provenance is stripped. Client-submitted messages carry ``promptSource="sdk"``
    AND ``permissionMode="auto"``; rows the CLI writes itself (the Stop interrupt
    marker, tool-result rejections) carry ``None`` for both. A row is synthetic
    only when BOTH provenance fields are absent — the AND makes a single field's
    drift fail toward "not synthetic" (never hiding a real message). Provenance,
    not message text, is the structural signal. Bounded like
    ``_read_transcript_tool_results``; a missing key means the scan never reached
    that entry, which callers treat as "not synthetic" so real messages are never
    wrongly hidden.
    """
    if not _SESSION_ID_RE.fullmatch(session_id):
        return {}
    try:
        transcript_path = _resolve_session_file_path(session_id, directory)
    except Exception:
        return {}
    if transcript_path is None:
        return {}
    sources: dict[str, bool] = {}
    scanned_bytes = 0
    scanned_lines = 0
    try:
        with transcript_path.open("rb") as transcript:
            while scanned_lines < _TRANSCRIPT_MAX_LINES and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                if not line:
                    break
                scanned_bytes += len(line)
                scanned_lines += 1
                if len(line) > _TRANSCRIPT_MAX_LINE_BYTES:
                    while line and not line.endswith(b"\n") and scanned_bytes < _TRANSCRIPT_MAX_SCAN_BYTES:
                        remaining = _TRANSCRIPT_MAX_SCAN_BYTES - scanned_bytes
                        line = transcript.readline(min(_TRANSCRIPT_MAX_LINE_BYTES + 1, remaining + 1))
                        scanned_bytes += len(line)
                    continue
                try:
                    entry = json.loads(line.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeError, ValueError):
                    continue
                if isinstance(entry, dict) and entry.get("type") == "user" and isinstance(entry.get("uuid"), str):
                    sources[entry["uuid"]] = entry.get("promptSource") is None and entry.get("permissionMode") is None
        return sources
    except Exception:
        return {}


def _project_transcript(
    messages: list[Any],
    *,
    structured_results: dict[str, Any] | None = None,
    user_prompt_sources: dict[str, bool] | None = None,
    queued_prompts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Aggregate SDK ``SessionMessage`` objects into projection rows by turn.

    The SDK filters most transcript noise (``_is_visible_message`` keeps only
    user/assistant, drops meta/sidechain), so this shapes the survivors:

    - A string user message becomes one user row, except a complete
      ``task-notification`` envelope with required fields, a terminal status, and a
      ``tool-use-id`` found in this history. The public ``SessionMessage`` omits
      origin, so this is intentionally a strict best-effort classification. The
      notification's official message is still attached to the owning assistant row.
    - A user message whose ``content`` is a list holds ``tool_result`` blocks →
      not a row of its own; each result is stashed for pairing, and the official
      message is attached to the assistant row.
    - Adjacent-or-not assistant fragments that share one Anthropic ``message.id``
      collapse into one assistant row (``content`` = joined text, ``tool_events``
      = its ``tool_use`` blocks). ``thinking`` stays on ``info`` and is not copied
      into ``content``.
    - Each ``tool_use`` is then paired with its ``tool_result`` by
      ``tool_use_id``, filling ``result``/``is_error`` (``is_error`` None → False).

    ``created_at`` is omitted: ``SessionMessage`` has no per-message timestamp.
    ``info`` is the official message objects, not a hand-copied field list.
    """
    tool_results: dict[str, tuple[Any, bool]] = {}
    structured_results = structured_results or {}
    user_prompt_sources = user_prompt_sources or {}
    known_tool_use_ids = _known_tool_use_ids(messages)
    turns: dict[str, _AssistantTurn] = {}
    pending_sdk: dict[str, list[dict[str, Any]]] = {}
    # Rows in emission order; assistant entries are the mutable _AssistantTurn,
    # user entries the finished dict. Converted to plain rows at the end.
    ordered: list[dict[str, Any] | _AssistantTurn] = []

    for message in messages:
        raw = message.message
        content = raw.get("content") if isinstance(raw, dict) else raw
        payload = _public_sdk_message(message)
        if message.type == "user":
            # Sidechain/subagent user envelopes are runtime plumbing, never human
            # turns. Keep this classification here so history and live
            # correlation consume the exact same user projection.
            if getattr(message, "parent_tool_use_id", None) is not None:
                continue
            # Provenance (top-level promptSource + permissionMode) is the
            # structural signal for a CLI-written row; the reader collapses it to
            # an is_synthetic bool. Default False keeps a real message real when
            # the scan never reached its entry.
            synthetic = user_prompt_sources.get(message.uuid, False)
            if isinstance(content, str):
                tool_use_id = _task_notification_tool_use_id(content, known_tool_use_ids)
                if tool_use_id is None:
                    row: dict[str, Any] = {"id": message.uuid, "role": "user", "content": content, "info": [payload]}
                    if synthetic:
                        row["synthetic"] = True
                    ordered.append(row)
                else:
                    _attach_sdk(turns, tool_use_id, payload, pending_sdk)
            elif isinstance(content, list):
                tool_use_ids: list[str] = []
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        tool_use_id = str(block.get("tool_use_id") or "")
                        tool_use_ids.append(tool_use_id)
                        is_error = block.get("is_error")
                        tool_results[tool_use_id] = (
                            block.get("content"),
                            False if is_error is None else bool(is_error),
                        )
                user_row = _project_user_content(message.uuid, content)
                if user_row is not None:
                    if synthetic:
                        user_row["synthetic"] = True
                    user_row["info"] = [payload]
                    ordered.append(user_row)
                else:
                    attached: set[int] = set()
                    for tool_use_id in tool_use_ids:
                        for turn in turns.values():
                            if any(event.tool_use_id == tool_use_id for event in turn.tool_events):
                                if id(turn) not in attached:
                                    turn.info.append(payload)
                                    attached.add(id(turn))
                                break
                        else:
                            pending_sdk.setdefault(tool_use_id, []).append(payload)
            continue

        # assistant: merge fragments by message.id (falls back to uuid).
        message_id = raw.get("id") if isinstance(raw, dict) else None
        group_key = message_id or message.uuid
        turn = turns.get(group_key)
        if turn is None:
            turn = _AssistantTurn(message_id=group_key, run_id=message_id)
            turns[group_key] = turn
            ordered.append(turn)
        turn.info.append(payload)
        if isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                block_type = block.get("type")
                if block_type == "text":
                    turn.text += block.get("text", "")
                elif block_type == "tool_use":
                    tool_use_id = str(block.get("id") or "")
                    turn.tool_events.append(
                        _ToolEvent(
                            tool_use_id=tool_use_id,
                            name=_public_tool_name(str(block.get("name") or "")),
                            args=block.get("input", {}),
                        )
                    )
                    turn.info.extend(pending_sdk.pop(tool_use_id, []))
        elif isinstance(content, str):
            turn.text += content

    for turn in turns.values():
        for event in turn.tool_events:
            paired = tool_results.get(event.tool_use_id)
            if paired is not None:
                event.result, event.is_error = paired
                event.has_result = True
                if event.name == "Edit":
                    event.structured_result = _normalize_edit_tool_result(
                        structured_results.get(event.tool_use_id),
                        event.args,
                        succeeded=not event.is_error,
                    )

    if queued_prompts:
        _insert_queued_prompts(ordered, queued_prompts)

    return [entry.to_row() if isinstance(entry, _AssistantTurn) else entry for entry in ordered]


# Structural conformance: fail fast at import if the shapes drift from the port.
_PORT_CHECK: SdkRuntimePort = ClaudeAgentSdkRuntime()

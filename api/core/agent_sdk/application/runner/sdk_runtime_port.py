"""SDK session port — the abstract SDK-conversation boundary for the Runner.

Task 4 owns this port because the SessionActor is its first consumer and best
knows the shape it needs (Clean Architecture: inner layer owns the interface).
Task 5's ``ClaudeAgentSdkRuntime`` implements it and is the only place allowed to
import ``claude_agent_sdk``. This module MUST NOT import ``claude_agent_sdk`` or
``docker`` — it defines Protocols and a backend-neutral message shape only.

The SessionActor consumes a stream of :class:`SdkMessage` values from a
:class:`RuntimeSession`. Each concrete message kind mirrors what Claude Code
emits, projected to a neutral form so the actor's state machine never touches SDK
types:

- ``SdkTextDelta``   incremental assistant text (StreamEvent text_delta)
- ``SdkThinkingDelta`` incremental assistant thinking (StreamEvent thinking_delta)
- ``SdkToolEvent``   a tool call or tool result, correlated by ``tool_use_id``
- ``SdkResult``      a run's terminal message, ``status`` success | aborted | failed
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from core.agent_sdk.application.contracts import RuntimeUserInput, SessionMessageView
from core.agent_sdk.application.runner.knowledge_inject import KnowledgeInjectOutcome
from core.agent_sdk.permission_modes import SdkPermissionMode


@dataclass(frozen=True)
class SdkTextDelta:
    """Incremental assistant text for the current run (maps to SSE ``message``)."""

    text: str
    uuid: str | None = None
    sdk_session_id: str | None = None
    # Anthropic message.id: shared by all fragments of one assistant message, so
    # the front-end can merge partial deltas with the complete block and group a
    # turn's text. None when the SDK message carried no id.
    message_id: str | None = None
    # The parent Task/Agent tool_use id when this text originates inside a
    # subagent; None for main-agent output. The front-end uses it to nest
    # subagent activity under its spawning tool call.
    parent_tool_use_id: str | None = None


@dataclass(frozen=True)
class SdkThinkingDelta:
    """Incremental assistant thinking for the current run (maps to SSE ``thinking``)."""

    text: str
    uuid: str | None = None
    sdk_session_id: str | None = None
    message_id: str | None = None
    parent_tool_use_id: str | None = None


@dataclass(frozen=True)
class SdkToolEvent:
    """A tool call, result, or progress tick (maps to SSE ``agent_thought``).

    ``tool_progress`` is a non-terminal progress frame correlated to an in-flight
    ``tool_use`` by ``tool_use_id``; its ``payload`` carries ``bytes_written`` and
    the optional ``bytes_total``. It never closes the tool card.
    """

    kind: Literal["tool_use", "tool_result", "tool_progress"]
    tool_use_id: str
    name: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    uuid: str | None = None
    sdk_session_id: str | None = None
    # See SdkTextDelta: message grouping key and subagent attribution.
    message_id: str | None = None
    parent_tool_use_id: str | None = None


@dataclass(frozen=True)
class SdkResult:
    """A run's terminal message.

    ``status`` is ``success`` for a normal completion (maps to SSE
    ``message_end``), ``aborted`` for the result drained after ``interrupt()``
    (maps to the neutral ``error`` / ``agent_stopped`` terminal), or ``failed``
    for an SDK terminal error (maps to ``error`` / ``sdk_result_error``).
    ``metadata`` carries usage/model/stop_reason and safe error diagnostics.
    """

    status: Literal["success", "aborted", "failed"]
    # Origin of the SDK turn. ``human``/None closes a pending user Run; autonomous
    # origins such as ``task-notification`` are emitted without consuming that FIFO.
    origin_kind: str | None = None
    result_text: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    uuid: str | None = None
    sdk_session_id: str | None = None


@dataclass(frozen=True)
class SdkSystemNotice:
    """A non-conversational SDK message passed through to the front-end.

    Covers SystemMessage (init and its task_* subtypes), rate-limit, conversation
    reset, hook events, mirror errors — anything that is not assistant text, a
    tool event, or a run terminal. ``system_type`` is the SDK subtype/kind used
    to route rendering; ``data`` is the message's payload verbatim. Whether and
    how to render each type is a front-end UX choice, not a backend filter.
    """

    system_type: str
    data: dict[str, Any] = field(default_factory=dict)
    uuid: str | None = None
    sdk_session_id: str | None = None
    parent_tool_use_id: str | None = None


# The neutral SDK message union the SessionActor reads.
SdkMessage = SdkTextDelta | SdkThinkingDelta | SdkToolEvent | SdkResult | SdkSystemNotice


InteractionKind = Literal["tool_permission", "ask_question", "exit_plan"]


@dataclass(frozen=True)
class InteractionRequest:
    """A neutral HITL request the SDK ``can_use_tool`` callback surfaced.

    The adapter mints this from a real ``ToolPermissionContext`` and hands it to
    the :class:`PermissionHandler` the SessionActor supplies; the actor projects
    it to an ``interaction_required`` SSE event and awaits the user's answer.
    ``tool_use_id`` is the SDK correlation key (always populated in the callback);
    ``kind`` drives how the front-end renders and how the answer maps back to a
    :class:`InteractionDecision`. ``tool_input`` is the raw SDK input — the
    projection layer is responsible for redacting sensitive fields before it
    reaches a client or a log.
    """

    tool_use_id: str
    kind: InteractionKind
    tool_name: str
    tool_input: dict[str, Any] = field(default_factory=dict)
    title: str | None = None
    display_name: str | None = None
    description: str | None = None
    blocked_path: str | None = None
    suggestions_available: bool = False


@dataclass(frozen=True)
class InteractionDecision:
    """The user's answer to an :class:`InteractionRequest`.

    ``behavior`` is the coarse allow/deny the adapter turns into a
    ``PermissionResultAllow`` / ``PermissionResultDeny``. ``updated_input`` carries
    the modified tool input for an ``ask_question`` answer (the SDK expects the
    answers merged back into the tool input) or a redirected path;
    ``permission_mode`` selects the session mode restored after an approved plan;
    ``interrupt`` maps to ``PermissionResultDeny(interrupt=True)`` to abort the
    run. Only the fields relevant to the request's kind are set.
    """

    behavior: Literal["allow", "deny"]
    updated_input: dict[str, Any] | None = None
    permission_mode: Literal["default", "acceptEdits"] | None = None
    message: str = ""
    interrupt: bool = False


# The async callback the SessionActor supplies so the adapter can raise a HITL
# request out of ``can_use_tool`` and await the user's decision. The adapter owns
# translating to/from real SDK permission types; the actor owns the pending
# future, the SSE projection, and the answer routing (Clean Architecture: the
# inner layer defines the interface, the adapter implements against the SDK).
PermissionHandler = Callable[[InteractionRequest], Awaitable[InteractionDecision]]


@runtime_checkable
class RuntimeSession(Protocol):
    """One Session's live SDK conversation channel.

    Mirrors architecture §6.1: one client, one transport, one output reader, one
    resume context. ``messages()`` is the single output stream the actor reads for
    the whole Session lifetime — it must be called exactly once per session.
    """

    async def send(self, user_input: RuntimeUserInput) -> None:
        """Deliver backend-neutral user input to the SDK (starts a run)."""
        ...

    async def current_user_message(self) -> SessionMessageView | None:
        """Consume and return the oldest authoritative projected user turn."""
        ...

    def messages(self) -> AsyncIterator[SdkMessage]:
        """Return the single long-lived output stream of SDK messages."""
        ...

    async def interrupt(self) -> None:
        """Interrupt the in-flight run; the SDK drains to an aborted result."""
        ...

    async def set_permission_mode(self, mode: SdkPermissionMode) -> None:
        """Change the SDK permission mode, including internal run-scoped modes.

        Applies to tool requests produced after it takes effect; it does not
        retroactively resolve an already-pending interaction (决策 6).
        """
        ...

    async def set_disallowed_tools(self, tools: frozenset[str]) -> None:
        """Atomically replace the actor-owned dynamic tool deny set."""
        ...

    async def set_model(self, model: str | None) -> None:
        """Change the session's model mid-conversation; ``None`` resets to default."""
        ...

    async def abort(self) -> None:
        """Cancel in-process tools, kill the CLI, and confirm process exit.

        Graceful SDK cleanup is owned separately by the actor/registry. A normal
        return means the old process can no longer write the transcript and a
        replacement actor may safely resume it; implementations raise when that
        guarantee cannot be made.
        """
        ...

    async def disconnect(self) -> None:
        """Tear down the client/transport/subprocess (idle release or close)."""
        ...


@runtime_checkable
class SdkRuntimePort(Protocol):
    """Opens a :class:`RuntimeSession` for a Session id.

    The concrete Docker/SDK implementation lives in Task 5
    (``core.agent_sdk.adapters.claude_agent_sdk_runtime``). ``options`` is the
    backend-specific launch config (Task 5 builds ``ClaudeAgentOptions``); this
    port keeps it opaque so the actor stays SDK-agnostic.

    ``permission_handler`` is the actor-supplied HITL callback. When present and
    the launch config resolves to an interactive permission mode, the adapter
    wires it into ``can_use_tool`` so a gated tool call raises an
    :class:`InteractionRequest` and awaits the user's :class:`InteractionDecision`.
    ``None`` (or a non-interactive / bypass mode) keeps the legacy auto-approve
    behavior with no reverse channel.
    """

    async def open(
        self,
        session_id: str,
        options: Any,
        permission_handler: PermissionHandler | None = None,
    ) -> tuple[RuntimeSession, KnowledgeInjectOutcome]:
        """Open (or resume) the SDK session and return its channel plus eager-knowledge outcome."""
        ...

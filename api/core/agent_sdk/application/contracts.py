"""Pure application-layer contracts for the App container runtime.

These are the wire/command shapes exchanged across the three-hop Preview path
(browser <-> Console API <-> Node Agent <-> Agent Runner). Authoritative source:
``docs/action/需求开发/05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md``
(§2 identity, §3.4 SSE, §6 SessionMessageView).

Hard boundary (Global Constraint G, replaceable runtime backend): this module and
its sibling ports/app_runtime modules MUST NOT import ``claude_agent_sdk`` or
``docker``. Every object here is plain, JSON-serializable, and backend-agnostic —
no Docker-specific field (container id, image, mounts) leaks into the generic
runtime reference/status.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.agent_sdk.permission_modes import SessionPermissionMode

RunResponseMode = Literal["streaming", "blocking"]


class RunExecutionPolicy(BaseModel):
    """Internal per-Run policy; never exposed as mutable Session state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    response_mode: RunResponseMode = "streaming"
    permission_mode: Literal["dontAsk"] | None = None
    disallowed_tools: frozenset[str] = Field(default_factory=frozenset)

    @classmethod
    def blocking(cls) -> RunExecutionPolicy:
        return cls(
            response_mode="blocking",
            permission_mode="dontAsk",
            disallowed_tools=frozenset(
                {
                    "AskUserQuestion",
                    "EnterPlanMode",
                    "ExitPlanMode",
                    "Agent",
                    "TaskCreate",
                    "TaskUpdate",
                    "TaskGet",
                    "TaskList",
                    "Monitor",
                    "TaskOutput",
                    "TaskStop",
                }
            ),
        )


# The SSE event names (§3.4). ``event`` is a field *inside* the JSON payload,
# not an SSE protocol ``event:`` line — transport stays Dify's single ``data: {json}``.
SseEventName = Literal[
    "message_accepted",  # first event, message enqueued
    "message_committed",  # SDK accepted user content and assigned its UUID
    "message",  # answer text delta (only from StreamEvent text_delta), incremental
    "thinking",  # thinking text delta (StreamEvent thinking_delta), incremental
    "agent_thought",  # tool call / result, correlated by tool_use_id
    "message_end",  # current Run finished (usage/model/stop_reason metadata); Session stays open
    "error",  # failure or neutral Stop (agent_stopped, status=499)
    "system",  # non-conversational SDK notice (init / task_* / rate_limit / conversation_reset / hook / mirror_error)
    "interaction_required",  # HITL: a run is waiting on a user decision (kind-tagged)
    "interaction_resolved",  # HITL: a pending interaction was answered / cancelled / expired
    "runtime_state",  # session model + permission mode (init and after a switch)
]

MessageRole = Literal["user", "assistant"]


class FileRef(BaseModel):
    """Deprecated workspace-file contract retained for compatible deserialization."""

    model_config = ConfigDict(extra="forbid")
    path: str
    name: str


class RuntimeAttachment(BaseModel):
    """Trusted attachment metadata reconstructed by the Node after an atomic claim."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    upload_id: str
    relative_path: str
    original_name: str
    kind: Literal["image", "pdf", "text"]
    media_type: str
    size: int
    sha256: str
    width: int | None = None
    height: int | None = None


class RuntimeUserInput(BaseModel):
    """Backend-neutral user input delivered to a runtime adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    client_message_id: str
    text: str = ""
    # Caller-owned Dify tool executor identity; never changes Claude's own
    # create/resume session id. None preserves the platform-session fallback.
    session_key: str | None = None
    attachments: list[RuntimeAttachment] = Field(default_factory=list)
    claim_id: str | None = None
    tenant_id: str | None = None
    actor_type: Literal["account", "end_user", "service_end_user"] | None = None
    actor_id: str | None = None
    ephemeral: bool = False


class SendMessageCommand(RuntimeUserInput):
    """POST ``/preview/sessions/{session_id}/messages`` body (§3.1 / §5).

    ``client_message_id`` is a browser-minted UUID used for correlation and
    diagnostics; it is not a dedup guarantee.
    """

    model_config = ConfigDict(extra="forbid")

    files: list[FileRef] = Field(default_factory=list)


class ExecuteRunCommand(SendMessageCommand):
    """Internal atomic Run request carrying its response and execution policy."""

    execution_policy: RunExecutionPolicy = Field(default_factory=RunExecutionPolicy)
    # None leaves the stored instruction unchanged. "" deletes it.
    trigger_instruction: str | None = None


class StopCommand(BaseModel):
    """POST ``/preview/sessions/{session_id}/stop`` body (§3.2).

    Triggers SDK ``interrupt()``; the Run drains to a ResultMessage and the
    Session is retained so it can continue.
    """

    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    run_id: str | None = None


@dataclass(frozen=True)
class RunExecution:
    """An atomically started Run and its finite, run-scoped event stream."""

    run_id: str
    events: AsyncGenerator[SseEvent, None]
    response_mode: RunResponseMode = "streaming"


InteractionKind = Literal["tool_permission", "ask_question", "exit_plan"]


class ResolveInteractionCommand(BaseModel):
    """Answer one pending HITL interaction (决策 3, kind-tagged).

    Routed by ``request_id`` to the SessionActor's InteractionBroker, which
    resolves the pending ``can_use_tool`` future — NOT enqueued behind normal
    messages (that would deadlock the run awaiting the callback). ``behavior`` is
    the coarse allow/deny; ``updated_input`` carries an ``ask_question`` answer
    merged back into the tool input; ``permission_mode`` selects the post-plan
    execution mode when approving ``exit_plan``; ``interrupt`` aborts the run on
    a deny.
    """

    model_config = ConfigDict(extra="forbid")

    request_id: str
    run_id: str | None = None
    kind: InteractionKind
    behavior: Literal["allow", "deny"]
    updated_input: dict[str, Any] | None = None
    permission_mode: Literal["default", "acceptEdits"] | None = None
    message: str = ""
    interrupt: bool = False


class SetPermissionModeCommand(BaseModel):
    """Change the session's permission mode mid-conversation (control command).

    Serialized on the actor's command queue so a switch never resolves an
    already-pending interaction (决策 6); it applies to tool requests produced
    after it takes effect.
    """

    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    mode: SessionPermissionMode


class SetModelCommand(BaseModel):
    """Change the session's model mid-conversation; ``None`` resets to default."""

    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    model: str | None = None


class SseEvent(BaseModel):
    """One Preview SSE event before it is serialized to ``data: {json}\\n\\n``.

    The five common fields (§3.4) and the event name form the envelope; the
    per-event body lives in ``payload``. ``to_wire()`` flattens envelope + payload
    into a single-level dict so the transport layer can emit one JSON object.
    Envelope fields always win over colliding payload keys.
    """

    model_config = ConfigDict(extra="forbid")

    event: SseEventName
    session_id: str
    sdk_session_id: str | None = None
    run_id: str | None = None
    sequence: int = 0
    sdk_uuid: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        """Flatten envelope + payload into a single-level, JSON-serializable dict."""
        wire: dict[str, Any] = dict(self.payload)
        wire.update(
            {
                "event": self.event,
                "session_id": self.session_id,
                "sdk_session_id": self.sdk_session_id,
                "run_id": self.run_id,
                "sequence": self.sequence,
                "sdk_uuid": self.sdk_uuid,
            }
        )
        return wire


class SessionMessageView(BaseModel):
    """Read projection of one session message (§6).

    Body is projected from the Claude SDK ``get_session_messages`` output; the
    platform never parses the private session-file format nor rebuilds bodies
    from a legacy Message table. ``id`` is the ``sdk_uuid`` or a platform message
    id; ``run_id`` may be absent for user turns.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    role: MessageRole
    content: str
    created_at: int = 0
    run_id: str | None = None
    tool_events: list[dict[str, Any]] = Field(default_factory=list)
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    # Official session messages that produced this row, serialized as-is
    # except redacted attachment bytes and thinking signatures. New SDK fields
    # arrive here without a per-field projection.
    info: list[dict[str, Any]] = Field(default_factory=list)
    # True when the row was written by the CLI itself (e.g. the interrupt marker
    # emitted on Stop) rather than submitted by the client. Provenance-based, not
    # content-based: a real SDK message carries ``promptSource="sdk"``, a CLI row
    # has none. The frontend renders these distinctly instead of as a user bubble.
    synthetic: bool = False


class RuntimeRef(BaseModel):
    """Backend-agnostic handle to one runtime instance.

    Deliberately generic: ``runtime_backend`` names the implementation
    (``"docker"`` first, swappable later) and ``runtime_id`` is that backend's
    opaque instance id. No Docker-specific field is exposed here so the
    :class:`~core.agent_sdk.application.app_runtime.AppRuntime` port stays
    replaceable.
    """

    model_config = ConfigDict(extra="forbid")

    runtime_backend: str
    runtime_id: str


class RuntimeStatus(BaseModel):
    """Result of ``AppRuntime.inspect`` — liveness plus backend-neutral metadata.

    ``running`` is the only always-present state bit. ``healthy`` reflects the
    ``GET /health`` probe when a container is up (``None`` when not applicable),
    ``endpoint`` is the ``127.0.0.1:{port}`` bind once known, and ``detail``
    carries any extra backend-neutral metadata.
    """

    model_config = ConfigDict(extra="forbid")

    runtime_id: str
    running: bool
    healthy: bool | None = None
    endpoint: str | None = None
    detail: dict[str, Any] = Field(default_factory=dict)

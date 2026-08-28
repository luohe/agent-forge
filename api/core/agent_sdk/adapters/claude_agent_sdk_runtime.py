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

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from core.agent_sdk.application.runner.sdk_runtime_port import (
    RuntimeSession,
    SdkMessage,
    SdkResult,
    SdkRuntimePort,
    SdkTextDelta,
    SdkToolEvent,
)

# Container-fixed paths (Global Constraints / Task 0 freeze): the session cwd and
# the Claude config dir are the two persisted mounts; nothing else is writable.
WORKSPACE_CWD = "/app-data/workspace"
CLAUDE_CONFIG_DIR = "/app-data/claude"

# First-phase tool policy (Global Constraints): open the full Claude Code tool set.
ALL_TOOLS = ("Read", "Write", "Edit", "Grep", "Glob", "Bash", "WebSearch")

# Terminal reasons the CLI reports for an interrupted turn (§6.3 / SDK docs).
_ABORTED_TERMINAL_REASONS = frozenset({"aborted_streaming", "aborted_tools"})


@dataclass(frozen=True)
class RuntimeLaunchRequest:
    """Backend-neutral launch config for one Session's SDK client.

    ``options`` on the port is opaque; this is the concrete shape the Runner's
    composition root (Task 6) builds and hands to :func:`build_options`. The
    Provider credentials are injected into the container environment by the Node
    Agent (Task 8), never carried here.
    """

    session_id: str
    model: str | None = None
    cwd: str = WORKSPACE_CWD
    claude_config_dir: str = CLAUDE_CONFIG_DIR
    resume: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)


def build_options(request: RuntimeLaunchRequest) -> ClaudeAgentOptions:
    """Build the ``ClaudeAgentOptions`` for one App container Session."""
    env = {"CLAUDE_CONFIG_DIR": request.claude_config_dir, **request.extra_env}
    return ClaudeAgentOptions(
        tools=list(ALL_TOOLS),
        allowed_tools=list(ALL_TOOLS),
        setting_sources=["project", "local", "user"],
        include_partial_messages=True,
        permission_mode="bypassPermissions",
        cwd=request.cwd,
        env=env,
        model=request.model,
        session_id=request.session_id,
        resume=request.resume,
        session_store=None,
    )


class SdkMessageTranslator:
    """Projects real SDK messages to the neutral :class:`SdkMessage` union.

    Stateful within a run: :meth:`translate` tracks whether any partial text
    delta was seen so the matching complete ``AssistantMessage`` text is dropped
    (avoiding duplicate answer text). A ``ResultMessage`` closes the run and
    resets that flag for the next one.
    """

    def __init__(self) -> None:
        self._saw_partial_text = False

    def translate(self, message: Any) -> list[SdkMessage]:
        if isinstance(message, StreamEvent):
            return self._translate_stream_event(message)
        if isinstance(message, AssistantMessage):
            return self._translate_assistant(message)
        if isinstance(message, UserMessage):
            return self._translate_user(message)
        if isinstance(message, ResultMessage):
            return self._translate_result(message)
        # Unknown / unmodeled message kind (SystemMessage, RateLimitEvent, ...):
        # ignore it rather than crash the reader (plan: "记类型名不崩").
        return []

    def _translate_stream_event(self, message: StreamEvent) -> list[SdkMessage]:
        text = _extract_text_delta(message.event)
        if text is None:
            return []
        self._saw_partial_text = True
        return [SdkTextDelta(text=text, uuid=message.uuid, sdk_session_id=message.session_id)]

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
                    )
                )
            elif isinstance(block, TextBlock) and not self._saw_partial_text:
                # No partial delta streamed this run: degrade the complete text
                # to a single delta so the answer still reaches the front-end once.
                out.append(SdkTextDelta(text=block.text, uuid=message.uuid, sdk_session_id=message.session_id))
                self._saw_partial_text = True
        return out

    def _translate_user(self, message: UserMessage) -> list[SdkMessage]:
        if not isinstance(message.content, list):
            return []
        out: list[SdkMessage] = []
        for block in message.content:
            if isinstance(block, ToolResultBlock):
                out.append(
                    SdkToolEvent(
                        kind="tool_result",
                        tool_use_id=block.tool_use_id,
                        payload=_tool_result_payload(block),
                        uuid=message.uuid,
                        sdk_session_id=None,
                    )
                )
        return out

    def _translate_result(self, message: ResultMessage) -> list[SdkMessage]:
        self._saw_partial_text = False  # close the run; reset for the next one
        aborted = message.terminal_reason in _ABORTED_TERMINAL_REASONS
        status = "aborted" if aborted else "success"
        return [
            SdkResult(
                status=status,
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


def _tool_result_payload(block: ToolResultBlock) -> dict[str, Any]:
    payload: dict[str, Any] = {"content": block.content}
    if block.is_error is not None:
        payload["is_error"] = block.is_error
    return payload


def _result_metadata(message: ResultMessage) -> dict[str, Any]:
    """Carry usage/model/stop_reason for a successful run's message_end."""
    metadata: dict[str, Any] = {}
    if message.usage is not None:
        metadata["usage"] = message.usage
    if message.model_usage is not None:
        metadata["model_usage"] = message.model_usage
    if message.stop_reason is not None:
        metadata["stop_reason"] = message.stop_reason
    if message.total_cost_usd is not None:
        metadata["total_cost_usd"] = message.total_cost_usd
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
            async for sdk_message in self._client.receive_messages():
                for neutral in self._translator.translate(sdk_message):
                    yield neutral

        return _gen()

    async def interrupt(self) -> None:
        await self._client.interrupt()

    async def disconnect(self) -> None:
        await self._client.disconnect()


class ClaudeAgentSdkRuntime:
    """Opens a real ``ClaudeSDKClient`` per Session (implements SdkRuntimePort).

    ``client_factory`` is injected so tests can drive a fake client; in
    production it defaults to constructing a real ``ClaudeSDKClient`` from the
    ``ClaudeAgentOptions`` produced by :func:`build_options`.
    """

    def __init__(self, client_factory: Callable[[ClaudeAgentOptions], ClaudeSDKClient] | None = None) -> None:
        self._client_factory = client_factory or _default_client_factory

    async def open(self, session_id: str, options: Any) -> RuntimeSession:
        client = self._client_factory(options)
        await client.connect()
        return _ClaudeRuntimeSession(client)


def _default_client_factory(options: ClaudeAgentOptions) -> ClaudeSDKClient:
    return ClaudeSDKClient(options=options)


# Structural conformance: fail fast at import if the shapes drift from the port.
_PORT_CHECK: SdkRuntimePort = ClaudeAgentSdkRuntime()

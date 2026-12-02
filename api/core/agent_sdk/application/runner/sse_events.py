"""Builders for the five Preview SSE events (§3.4).

Each helper returns a :class:`~core.agent_sdk.application.contracts.SseEvent`
with the common envelope (``session_id`` / ``sdk_session_id`` / ``run_id`` /
``sequence`` / ``sdk_uuid``) filled and the per-event body placed in ``payload``.
The ``SessionActor`` owns the monotonic ``sequence`` and passes it in; these
helpers never allocate sequence numbers themselves.

Terminal codes are written into ``payload["code"]`` so a Run's outcome is
readable off the wire without inspecting the event name: a normal completion
carries ``completed`` (on the ``message_end`` event) and a Stop carries
``agent_stopped`` with ``status=499`` (on a neutral ``error`` event).

This module is application-layer: it imports only the contracts and MUST NOT
import ``claude_agent_sdk`` or ``docker``.
"""

from __future__ import annotations

from typing import Any

from core.agent_sdk.application.contracts import SessionMessageView, SseEvent

# Neutral Stop terminal (§3.2 / §3.4): the Run was interrupted, not failed.
AGENT_STOPPED_CODE = "agent_stopped"
AGENT_STOPPED_STATUS = 499

# Normal completion terminal, carried on the message_end event's payload so the
# front-end/tests read one uniform ``code`` field across both terminal kinds.
COMPLETED_CODE = "completed"
SDK_RESULT_ERROR_CODE = "sdk_result_error"
SDK_RESULT_ERROR_STATUS = 502


def message_accepted(
    *,
    session_id: str,
    run_id: str,
    client_message_id: str,
    message: SessionMessageView,
    sequence: int,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """First event of a Run, including a safe display snapshot for onlookers."""
    return SseEvent(
        event="message_accepted",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        payload={"client_message_id": client_message_id, "message": message.model_dump()},
    )


def message_committed(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    client_message_id: str,
    message: SessionMessageView,
    sdk_session_id: str | None = None,
) -> SseEvent:
    return SseEvent(
        event="message_committed",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        payload={"client_message_id": client_message_id, "message": message.model_dump()},
    )


def message_delta(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    text: str,
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
    message_id: str | None = None,
    parent_tool_use_id: str | None = None,
) -> SseEvent:
    """Incremental assistant answer text (from a single ``text_delta``).

    ``message_id`` groups a turn's fragments (front-end merges partial+complete);
    ``parent_tool_use_id`` attributes the text to a subagent (None = main agent).
    Both ride in the payload so the wire carries them without envelope changes.
    """
    return SseEvent(
        event="message",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={"answer": text, "message_id": message_id, "parent_tool_use_id": parent_tool_use_id},
    )


def thinking_delta(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    text: str,
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
    message_id: str | None = None,
    parent_tool_use_id: str | None = None,
) -> SseEvent:
    """Incremental assistant thinking (from a single ``thinking_delta``)."""
    return SseEvent(
        event="thinking",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={"thinking": text, "message_id": message_id, "parent_tool_use_id": parent_tool_use_id},
    )


def agent_thought(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    tool_event: dict[str, Any],
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
    message_id: str | None = None,
    parent_tool_use_id: str | None = None,
) -> SseEvent:
    """A tool call or tool result, correlated by ``tool_use_id`` inside ``tool_event``.

    ``message_id`` / ``parent_tool_use_id`` carry the same grouping + subagent
    attribution as :func:`message_delta`.
    """
    return SseEvent(
        event="agent_thought",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={**dict(tool_event), "message_id": message_id, "parent_tool_use_id": parent_tool_use_id},
    )


def message_end(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    metadata: dict[str, Any] | None = None,
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
) -> SseEvent:
    """Terminal event of a successful Run (``completed``); the Session stays open.

    ``metadata`` carries usage/model/stop_reason and is flattened into the wire
    body; ``code=completed`` marks the outcome uniformly with the Stop terminal.
    """
    payload: dict[str, Any] = {"code": COMPLETED_CODE}
    if metadata:
        payload.update(metadata)
    return SseEvent(
        event="message_end",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload=payload,
    )


def error(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    code: str,
    status: int,
    message: str = "",
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
    client_message_id: str | None = None,
) -> SseEvent:
    """A failure or neutral-Stop terminal, carrying ``code``/``status`` in payload."""
    payload: dict[str, Any] = {"code": code, "status": status, "message": message}
    if client_message_id is not None:
        payload["client_message_id"] = client_message_id
    return SseEvent(
        event="error",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload=payload,
    )


def agent_stopped(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """Neutral terminal for a Stopped Run (``agent_stopped``, ``status=499``)."""
    return error(
        session_id=session_id,
        run_id=run_id,
        sequence=sequence,
        code=AGENT_STOPPED_CODE,
        status=AGENT_STOPPED_STATUS,
        sdk_session_id=sdk_session_id,
    )


def system_notice(
    *,
    session_id: str,
    sequence: int,
    system_type: str,
    data: dict[str, Any],
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
    parent_tool_use_id: str | None = None,
) -> SseEvent:
    """A non-conversational SDK notice (init / task_* / rate_limit / etc.).

    ``system_type`` routes front-end rendering; ``data`` is the notice payload
    verbatim. Not tied to a run — ``run_id`` is None. Full passthrough: the
    front-end decides whether/how to render each system_type.
    """
    return SseEvent(
        event="system",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=None,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={"system_type": system_type, "data": data, "parent_tool_use_id": parent_tool_use_id},
    )


def knowledge_ready(
    *,
    session_id: str,
    sequence: int,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """Eager knowledge was written into the system prompt before connect."""
    return system_notice(
        session_id=session_id,
        sequence=sequence,
        system_type="knowledge_ready",
        data={"status": "ready"},
        sdk_session_id=sdk_session_id,
    )


def knowledge_failed(
    *,
    session_id: str,
    sequence: int,
    reason: str,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """Eager knowledge was skipped after a timeout, rejection, or empty result."""
    return system_notice(
        session_id=session_id,
        sequence=sequence,
        system_type="knowledge_failed",
        data={"status": "failed", "reason": reason},
        sdk_session_id=sdk_session_id,
    )


def knowledge_none(
    *,
    session_id: str,
    sequence: int,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """This launch had no eager knowledge to retrieve."""
    return system_notice(
        session_id=session_id,
        sequence=sequence,
        system_type="knowledge_none",
        data={"status": "none"},
        sdk_session_id=sdk_session_id,
    )


def interaction_required(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    request_id: str,
    interaction_kind: str,
    payload: dict[str, Any],
    takeover_principal: str | None = None,
    config_fingerprint: str | None = None,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """A HITL request awaiting a user decision (§3.1).

    ``request_id`` routes the answer; ``interaction_kind`` drives front-end
    rendering; ``takeover_principal`` lets the client show an operable card only
    to the current takeover holder. ``payload`` is the redacted, kind-specific
    body built by the projection layer (never the raw SDK tool input verbatim).
    """
    body = dict(payload)
    body.update(
        {
            "request_id": request_id,
            "interaction_kind": interaction_kind,
            "takeover_principal": takeover_principal,
            "config_fingerprint": config_fingerprint,
        }
    )
    return SseEvent(
        event="interaction_required",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        payload=body,
    )


def interaction_resolved(
    *,
    session_id: str,
    run_id: str | None,
    sequence: int,
    request_id: str,
    resolution: str,
    resolved_by: str | None = None,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """A pending interaction reached a terminal state (§3.2).

    ``resolution`` is one of allowed / denied / cancelled / expired /
    runtime_lost; ``resolved_by`` is the principal that answered (None for a
    system-driven cancel/expire). Lets every subscriber converge its UI,
    including non-takeover onlookers showing a read-only state.
    """
    return SseEvent(
        event="interaction_resolved",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        payload={"request_id": request_id, "resolution": resolution, "resolved_by": resolved_by},
    )


def runtime_state(
    *,
    session_id: str,
    sequence: int,
    model: str | None,
    permission_mode: str | None,
    available_permission_modes: list[str] | None = None,
    available_models: list[str] | None = None,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """The session's current runtime state (model + permission mode).

    Emitted at init and after a successful switch so the front-end menu reflects
    the live value. ``available_*`` are the role-resolved options (Published is
    constrained to the editor-published menu); ``None`` means "not advertised".
    """
    payload: dict[str, Any] = {"model": model, "permission_mode": permission_mode}
    if available_permission_modes is not None:
        payload["available_permission_modes"] = available_permission_modes
    if available_models is not None:
        payload["available_models"] = available_models
    return SseEvent(
        event="runtime_state",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=None,
        sequence=sequence,
        payload=payload,
    )

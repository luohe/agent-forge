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

from core.agent_sdk.application.contracts import SseEvent

# Neutral Stop terminal (§3.2 / §3.4): the Run was interrupted, not failed.
AGENT_STOPPED_CODE = "agent_stopped"
AGENT_STOPPED_STATUS = 499

# Normal completion terminal, carried on the message_end event's payload so the
# front-end/tests read one uniform ``code`` field across both terminal kinds.
COMPLETED_CODE = "completed"


def message_accepted(
    *,
    session_id: str,
    run_id: str,
    client_message_id: str,
    sequence: int,
    sdk_session_id: str | None = None,
) -> SseEvent:
    """First event of a Run: the enqueued message was accepted for processing."""
    return SseEvent(
        event="message_accepted",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        payload={"client_message_id": client_message_id},
    )


def message_delta(
    *,
    session_id: str,
    run_id: str,
    sequence: int,
    text: str,
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
) -> SseEvent:
    """Incremental assistant answer text (from a single ``text_delta``)."""
    return SseEvent(
        event="message",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={"answer": text},
    )


def agent_thought(
    *,
    session_id: str,
    run_id: str,
    sequence: int,
    tool_event: dict[str, Any],
    sdk_session_id: str | None = None,
    sdk_uuid: str | None = None,
) -> SseEvent:
    """A tool call or tool result, correlated by ``tool_use_id`` inside ``tool_event``."""
    return SseEvent(
        event="agent_thought",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload=dict(tool_event),
    )


def message_end(
    *,
    session_id: str,
    run_id: str,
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
) -> SseEvent:
    """A failure or neutral-Stop terminal, carrying ``code``/``status`` in payload."""
    return SseEvent(
        event="error",
        session_id=session_id,
        sdk_session_id=sdk_session_id,
        run_id=run_id,
        sequence=sequence,
        sdk_uuid=sdk_uuid,
        payload={"code": code, "status": status, "message": message},
    )


def agent_stopped(
    *,
    session_id: str,
    run_id: str,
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

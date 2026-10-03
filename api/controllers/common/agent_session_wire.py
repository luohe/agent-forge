"""Agent session SSE wire encoder shared by the Console (Preview) and Web
(Published) surfaces.

Both surfaces stream the same neutral :class:`RuntimeEvent` from the shared
session runtime, and the front-end decodes a single SSE contract
(``parseSessionEvent``). This module is the one place that translates a
``RuntimeEvent`` into that wire shape, so the two controllers cannot drift into
divergent event names / payload layouts (which would silently strand one
surface's events in the client). It is presentation-only: no DB, no runtime, no
transport — a pure function over the application-layer contract.
"""

from __future__ import annotations

from typing import Any

from core.agent_sdk.application.session_runtime.contracts import RuntimeEvent

# Neutral runtime event type -> front-end SSE event name. ``terminal`` is
# resolved separately (success vs failure) because it depends on the payload.
_EVENT_NAME: dict[str, str] = {
    "accepted": "message_accepted",
    "committed": "message_committed",
    "text": "message",
    "thinking": "thinking",
    "tool": "agent_thought",
    "system": "system",
    "interaction_required": "interaction_required",
    "interaction_resolved": "interaction_resolved",
    "runtime_state": "runtime_state",
}


def encode_session_event(event: RuntimeEvent) -> dict[str, Any]:
    """Flatten a ``RuntimeEvent`` into the front-end SSE frame.

    The payload fields are laid down first (so ``answer`` / tool fields sit at
    the top level the client reads), then the common envelope overwrites the
    reserved keys. A ``terminal`` becomes ``message_end`` on a clean completion
    and ``error`` otherwise, matching the client's terminal handling.
    """
    if event.type == "terminal":
        event_name = "message_end" if event.payload.get("code") == "completed" else "error"
    else:
        event_name = _EVENT_NAME[event.type]

    wire = dict(event.payload)
    wire.update(
        {
            "event": event_name,
            "session_id": event.session_id,
            "sdk_session_id": event.sdk_session_id,
            "run_id": event.run_id,
            "sequence": event.sequence,
            "sdk_uuid": event.event_id,
        }
    )
    return wire

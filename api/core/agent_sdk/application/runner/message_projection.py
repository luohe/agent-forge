"""Read projections from SDK session data to platform view models (§6).

These functions map the Claude SDK's ``list_sessions`` / ``get_session_messages``
outputs into the platform's neutral view shapes without parsing the private
session-file format. Inputs are plain dict-like rows (the Task 5 adapter feeds
real SDK output; tests feed equivalent fakes).
"""

from __future__ import annotations

from typing import Any

from core.agent_sdk.application.contracts import RuntimeUserInput, SessionMessageView


def project_sessions(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project raw session rows into lightweight ``{session_id, title, updated_at}``."""
    projected: list[dict[str, Any]] = []
    for row in rows:
        projected.append(
            {
                "session_id": row.get("session_id") or row.get("id", ""),
                "title": row.get("title", ""),
                "updated_at": row.get("updated_at", 0),
            }
        )
    return projected


def project_messages(rows: list[dict[str, Any]]) -> list[SessionMessageView]:
    """Project raw message rows into :class:`SessionMessageView` values."""
    return [project_message(row) for row in rows]


def project_message(row: dict[str, Any]) -> SessionMessageView:
    """Project one raw message row using the same shape as history hydration."""
    return SessionMessageView(
        id=row.get("id") or row.get("sdk_uuid", ""),
        role=row.get("role", "assistant"),
        content=row.get("content", ""),
        created_at=row.get("created_at", 0),
        run_id=row.get("run_id"),
        tool_events=row.get("tool_events", []),
        attachments=row.get("attachments", []),
        info=row.get("info") or [],
        synthetic=bool(row.get("synthetic")),
    )


def project_accepted_user_message(user_input: RuntimeUserInput) -> SessionMessageView:
    """Build a safe display-only snapshot before the SDK transcript is authoritative."""
    attachments = [
        {
            "kind": "image" if attachment.kind == "image" else "document",
            "name": attachment.original_name,
            "original_name": attachment.original_name,
            "media_type": attachment.media_type,
            "size": attachment.size,
            "width": attachment.width,
            "height": attachment.height,
            "previewable": attachment.kind == "image",
            "downloadable": False,
        }
        for attachment in user_input.attachments
    ]
    return SessionMessageView(
        id=user_input.client_message_id,
        role="user",
        content=user_input.text,
        created_at=0,
        attachments=attachments,
    )

from __future__ import annotations

import json
from typing import Any, Final

from core.agent_sdk.types import AgentEvent, TokenUsage, TranslatedEvent

MAX_OBSERVATION_SIZE: Final[int] = 32 * 1024
_TRUNCATED_SUFFIX: Final[str] = "...[truncated]"


def translate_event(
    event: AgentEvent,
    *,
    task_id: str,
    message_id: str,
    conversation_id: str,
    created_at: int,
) -> TranslatedEvent | None:
    if event.type == "assistant_message":
        return TranslatedEvent(
            event="message",
            data={
                "event": "message",
                "task_id": task_id,
                "id": message_id,
                "conversation_id": conversation_id,
                "answer": str(event.data.get("content", "")),
                "created_at": created_at,
            },
        )
    if event.type == "tool_use":
        return TranslatedEvent(
            event="tool_call",
            data={
                "event": "tool_call",
                "task_id": task_id,
                "id": message_id,
                "tool_name": str(event.data.get("name", "")),
                "tool_input": _coerce_json_object(event.data.get("input")),
                "position": int(event.data.get("position") or 1),
                "created_at": created_at,
            },
        )
    if event.type == "tool_result":
        return TranslatedEvent(
            event="tool_result",
            data={
                "event": "tool_result",
                "task_id": task_id,
                "id": message_id,
                "tool_name": str(event.data.get("name", "")),
                "observation": _truncate_observation(str(event.data.get("output", ""))),
                "position": int(event.data.get("position") or 1),
                "created_at": created_at,
            },
        )
    if event.type == "thinking":
        return TranslatedEvent(
            event="reasoning_chunk",
            data={
                "event": "reasoning_chunk",
                "task_id": task_id,
                "data": {
                    "message_id": message_id,
                    "reasoning": str(event.data.get("content", "")),
                    "is_final": bool(event.data.get("is_final", False)),
                },
            },
        )
    if event.type == "error":
        return TranslatedEvent(
            event="error",
            data={
                "event": "error",
                "task_id": task_id,
                "status": int(event.data.get("status") or 500),
                "code": str(event.data.get("code") or "internal_error"),
                "message": str(event.data.get("message") or "Agent execution failed"),
            },
        )
    if event.type == "session_end":
        usage = extract_usage([event])
        return TranslatedEvent(
            event="message_end",
            data={
                "event": "message_end",
                "task_id": task_id,
                "id": message_id,
                "conversation_id": conversation_id,
                "metadata": {
                    "usage": {
                        "prompt_tokens": usage.input_tokens,
                        "completion_tokens": usage.output_tokens,
                        "total_tokens": usage.total_tokens,
                    },
                    "retriever_resources": [],
                },
            },
        )
    return None


def build_thought_records(
    events: list[AgentEvent],
    *,
    message_id: str,
    user_id: str,
    user_role: str,
) -> list[dict[str, object]]:
    calls: dict[int, AgentEvent] = {}
    results: dict[int, AgentEvent] = {}
    for event in events:
        position = int(event.data.get("position") or 1)
        if event.type == "tool_use":
            calls[position] = event
        elif event.type == "tool_result":
            results[position] = event

    records: list[dict[str, object]] = []
    for position in sorted(calls):
        call = calls[position]
        result = results.get(position)
        tool_name = str(call.data.get("name", ""))
        tool_input = _coerce_json_object(call.data.get("input"))
        output = "" if result is None else _truncate_observation(str(result.data.get("output", "")))
        observation = _truncate_observation(json.dumps({tool_name: output}, ensure_ascii=False))
        records.append(
            {
                "message_id": message_id,
                "position": position,
                "thought": "",
                "tool": tool_name,
                "tool_input": json.dumps({tool_name: tool_input}, ensure_ascii=False),
                "observation": observation,
                "created_by_role": user_role,
                "created_by": user_id,
            }
        )
    return records


def extract_final_answer(events: list[AgentEvent]) -> str:
    return "".join(str(event.data.get("content", "")) for event in events if event.type == "assistant_message")


def extract_usage(events: list[AgentEvent]) -> TokenUsage:
    for event in reversed(events):
        if event.type != "session_end":
            continue
        usage = event.data.get("usage") or {}
        if not isinstance(usage, dict):
            return TokenUsage()
        return TokenUsage(
            input_tokens=int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
        )
    return TokenUsage()


def _coerce_json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        if isinstance(parsed, dict):
            return parsed
    return {}


def _truncate_observation(value: str) -> str:
    if len(value) <= MAX_OBSERVATION_SIZE:
        return value
    return value[:MAX_OBSERVATION_SIZE] + _TRUNCATED_SUFFIX

"""Tests for the Node → console tool-call relay client (Phase 3.2, ADR channel).

Locks the wire contract: CONTROL_TOKEN Bearer auth, exact paths, verbatim
``(status, body)`` relay, transport failures as ``ToolCallRelayError``, and
best-effort warmup (log-only, never raises).
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from core.agent_sdk.adapters.console_tool_call import ConsoleToolCallClient, ToolCallRelayError


def _client(handler) -> ConsoleToolCallClient:
    transport = httpx.MockTransport(handler)
    return ConsoleToolCallClient(
        control_plane_url="http://console:5001/",
        control_token="control-token-value",
        client=httpx.Client(transport=transport),
    )


def test_requires_control_plane_url_and_token() -> None:
    with pytest.raises(ValueError, match="CONTROL_PLANE_URL"):
        ConsoleToolCallClient(control_plane_url="", control_token="x")
    with pytest.raises(ValueError, match="CONTROL_TOKEN"):
        ConsoleToolCallClient(control_plane_url="http://console:5001", control_token="")


def test_execute_posts_payload_with_bearer_and_relays_verbatim() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["payload"] = json.loads(request.read())
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}]})

    client = _client(handler)
    status, body = asyncio.run(client.execute({"app_id": "app-1", "tool_name": "t"}))

    assert status == 200
    assert body == {"content": [{"type": "text", "text": "ok"}]}
    assert seen["url"] == "http://console:5001/console/api/agent-nodes/tool-calls"
    assert seen["auth"] == "Bearer control-token-value"
    assert seen["payload"] == {"app_id": "app-1", "tool_name": "t"}


def test_execute_relays_error_status_and_body_unchanged() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"type": "error", "error": {"type": "stale_runtime_instance"}})

    status, body = asyncio.run(_client(handler).execute({"tool_name": "t"}))

    assert status == 409
    assert body["error"]["type"] == "stale_runtime_instance"


def test_execute_raises_relay_error_on_transport_failure() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(ToolCallRelayError, match="unreachable"):
        asyncio.run(_client(handler).execute({"tool_name": "t"}))


def test_execute_raises_relay_error_on_non_json_body() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="bad gateway")

    with pytest.raises(ToolCallRelayError, match="non-JSON"):
        asyncio.run(_client(handler).execute({"tool_name": "t"}))


def test_warmup_posts_app_id_and_never_raises() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(204)

    asyncio.run(_client(handler).trigger_embedding_warmup("app-1"))

    assert seen["url"] == "http://console:5001/console/api/agent-nodes/embedding-warmup"


def test_warmup_swallows_transport_failures() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    # Best-effort: a console outage must not fail session open.
    asyncio.run(_client(handler).trigger_embedding_warmup("app-1"))


def test_warmup_logs_but_survives_error_status() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"type": "error"})

    asyncio.run(_client(handler).trigger_embedding_warmup("app-1"))


def test_execute_event_report_posts_to_event_report_path_and_relays() -> None:
    import json

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["payload"] = json.loads(request.read())
        return httpx.Response(200, json={"completed": True})

    client = _client(handler)
    status, body = asyncio.run(
        client.execute_event_report({"v": 1, "type": "session_run_state_changed", "app_id": "app-1"})
    )

    assert status == 200
    assert body == {"completed": True}
    assert seen["url"] == "http://console:5001/console/api/agent-nodes/event-report"
    assert seen["auth"] == "Bearer control-token-value"
    assert seen["payload"] == {"v": 1, "type": "session_run_state_changed", "app_id": "app-1"}


def test_execute_event_report_relays_error_status_and_body_unchanged() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"type": "error", "error": {"type": "stale_runtime_instance"}})

    status, body = asyncio.run(_client(handler).execute_event_report({"app_id": "app-1"}))

    assert status == 409
    assert body["error"]["type"] == "stale_runtime_instance"

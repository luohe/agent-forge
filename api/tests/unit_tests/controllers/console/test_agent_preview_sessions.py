"""Controller tests for the Preview session Console surface (Task 11, contract §3).

Exercises the thin controller directly (unwrapped resource methods + a Flask
request context), mocking the Task 10 service so owner-chain 404, 413/422 payload
guards, the SSE first event, and the 409 domain-error translation are asserted
without a live App/node. Route registration is asserted structurally.
"""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    EmptyMessageHTTPError,
    MessageTooLargeHTTPError,
)
from controllers.console.agent.preview_sessions import (
    PreviewSessionDetailApi,
    PreviewSessionEventsApi,
    PreviewSessionListApi,
    PreviewSessionMessagesApi,
    PreviewSessionStopApi,
)


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def _user() -> Mock:
    return Mock(id="acc-1", current_tenant_id="tenant-a")


AGENT_ID = "00000000-0000-0000-0000-0000000000a1"
SESSION_ID = "11111111-1111-1111-1111-111111111111"


# --- route registration ------------------------------------------------------


def test_preview_routes_registered() -> None:
    assert _urls_for(PreviewSessionListApi) == {"/agent/<uuid:agent_id>/preview/sessions"}
    assert _urls_for(PreviewSessionMessagesApi) == {
        "/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/messages"
    }
    assert _urls_for(PreviewSessionEventsApi) == {"/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/events"}
    assert _urls_for(PreviewSessionStopApi) == {"/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/stop"}
    assert _urls_for(PreviewSessionDetailApi) == {"/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>"}


# --- owner chain mismatch -> 404 (plan Step 1) -------------------------------


def test_owner_chain_mismatch_404(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value=None),
    )
    api = PreviewSessionListApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions", method="POST"):
        with pytest.raises(NotFound):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID)


# --- payload guards: 413 / 422 (plan Step 1) ---------------------------------


def test_text_over_64k_413(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    api = PreviewSessionMessagesApi()
    oversized = {"client_message_id": SESSION_ID, "text": "界" * 21846, "files": []}  # >65536 bytes UTF-8
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=oversized
    ):
        with pytest.raises(MessageTooLargeHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


def test_empty_text_and_no_files_422(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    api = PreviewSessionMessagesApi()
    empty = {"client_message_id": SESSION_ID, "text": "", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=empty
    ):
        with pytest.raises(EmptyMessageHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


# --- SSE first event message_accepted (plan Step 1) --------------------------


def test_send_injects_and_returns_ack(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )

    node_client = Mock()
    node_client.inject_message = Mock(return_value={"accepted": True})
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )

    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        result, status = unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        assert status == 200
        assert result == {"accepted": True}
        node_client.inject_message.assert_called_once_with(
            "app-1", SESSION_ID, {"client_message_id": SESSION_ID, "text": "hi", "files": []}
        )


def test_events_returns_sse_stream(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )

    def _fake_events(app_id, session_id):
        yield b'data: {"event":"message_accepted","sequence":0}\n\n'
        yield b'data: {"event":"message_end","code":"completed","sequence":1}\n\n'

    node_client = Mock()
    node_client.stream_events = _fake_events
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )

    api = PreviewSessionEventsApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/events", method="GET"):
        resp = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
        assert resp.headers["Content-Type"].startswith("text/event-stream")
        chunks = [c.decode("utf-8") if isinstance(c, bytes) else c for c in resp.response]
        body = "".join(chunks)
        assert "message_accepted" in body
        assert "message_end" in body


# --- unavailable instance -> 409 (plan Step 1) -------------------------------


def test_unavailable_instance_triggers_rebuild_and_reports_initializing(app: Flask, monkeypatch) -> None:
    # An unavailable row (e.g. its container was swept on node restart) must not
    # 409 nor bare-stream: it routes through the rebuild正道 and reports
    # initializing so the UI polls while the container is rebuilt on per-agent env.
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="unavailable")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    rebuild = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.refresh_agent_app_instance_config_task.delay",
        rebuild,
    )
    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    rebuild.assert_called_once_with("app-1")


def test_maintenance_instance_409(app: Flask, monkeypatch) -> None:
    # Maintenance is operator-driven: it must NOT auto-rebuild, so it still
    # surfaces as its own 409 rather than being routed through the正道.
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="maintenance")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        with pytest.raises(AppInstanceMaintenanceHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)


# --- initializing instance -> 409 (A1) ---------------------------------------


def test_initializing_instance_reports_initializing_without_duplicate_task(app: Flask, monkeypatch) -> None:
    # An initializing row means a lifecycle task is already in flight: report
    # initializing so the UI keeps polling, but do NOT enqueue another rebuild
    # (a duplicate would fight the running provision).
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="initializing")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    create = Mock()
    rebuild = Mock()
    monkeypatch.setattr("tasks.create_agent_app_instance_task.create_agent_app_instance_task.delay", create)
    monkeypatch.setattr("tasks.create_agent_app_instance_task.refresh_agent_app_instance_config_task.delay", rebuild)
    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    create.assert_not_called()
    rebuild.assert_not_called()


# --- lazy provisioning: no instance -> trigger + initializing (A2/A3) --------


def test_message_with_no_instance_triggers_provisioning(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    service = Mock()
    service.resolve_for_request = Mock(return_value=None)  # owner chain ok, no instance row
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    delay = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.create_agent_app_instance_task.delay",
        delay,
    )
    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    # Instead of a 500 on None.node_id, the cold path enqueues provisioning.
    delay.assert_called_once_with("app-1")


def test_detail_with_no_instance_reports_initializing(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    service = Mock()
    service.resolve_for_request = Mock(return_value=None)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    delay = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.create_agent_app_instance_task.delay",
        delay,
    )
    node_client = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )
    api = PreviewSessionDetailApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}", method="GET"):
        body, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    assert status == 200
    assert body["instance_status"] == "initializing"
    assert body["messages"] == []
    delay.assert_called_once_with("app-1")
    node_client.get_messages.assert_not_called()  # no node call for a missing instance


def test_detail_with_initializing_instance_skips_node_call(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="initializing")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    node_client = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )
    api = PreviewSessionDetailApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}", method="GET"):
        body, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    assert status == 200
    assert body["instance_status"] == "initializing"
    assert body["messages"] == []
    node_client.get_messages.assert_not_called()


# --- build_instance_service wiring (regression: app_resolver must be injected) ---


def test_build_instance_service_injects_owner_chain_app_resolver(monkeypatch) -> None:
    """Regression: build_instance_service MUST inject app_resolver.

    Without it the service falls back to ``lambda: None`` and resolve_for_request
    returns None for every instance — so every ready instance reads as
    "initializing" and Preview is stuck forever. Assert the constructed service's
    resolver delegates to the owner-chain resolve_preview_app_id.
    """
    from controllers.console.agent import preview_sessions

    seen: dict[str, str] = {}

    def _fake_owner_chain(*, tenant_id: str, agent_id: str) -> str:
        seen["tenant_id"] = tenant_id
        seen["agent_id"] = agent_id
        return "resolved-app"

    monkeypatch.setattr(preview_sessions, "resolve_preview_app_id", _fake_owner_chain)

    service = preview_sessions.build_instance_service()

    # The service exposes the injected resolver privately; calling it must route
    # through the owner chain (not the default None-returning lambda).
    assert service._app_resolver("tenant-x", "agent-y") == "resolved-app"
    assert seen == {"tenant_id": "tenant-x", "agent_id": "agent-y"}


# --- list endpoint gates on serviceable status (issue A: no lazy bare-ensure) --


def test_list_returns_empty_without_node_call_when_not_serviceable(app: Flask, monkeypatch) -> None:
    # A non-serviceable row (initializing / unavailable) must NOT reach the node:
    # the lazy proxy path would otherwise bare-ensure a credential-less container
    # (the "Not logged in" rebuild race). List is a read-only enumeration, so the
    # correct "not ready yet" answer is an empty list; the detail probe drives the
    # credentialed (re)build and initializing wait.
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="initializing")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    build_node_client = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client", build_node_client
    )

    api = PreviewSessionListApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions", method="GET"):
        result, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID)
        assert status == 200
        assert result == []
        build_node_client.assert_not_called()


def test_list_calls_node_when_serviceable(app: Flask, monkeypatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready")
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    node_client = Mock()
    node_client.list_sessions = Mock(return_value=[{"session_id": "s1"}])
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )

    api = PreviewSessionListApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions", method="GET"):
        result, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID)
        assert status == 200
        assert result == [{"session_id": "s1"}]
        node_client.list_sessions.assert_called_once_with("app-1")


# --- serviceable but container gone -> heal (缺口 A: self-heal on physical loss) --
# A READY row whose container was removed out-of-band (docker rm mid-session, node
# not restarted) is the state the DB machine could not otherwise leave: the node
# now answers RunnerContainerGone. The serviceable endpoints must catch it, flip
# the row UNAVAILABLE, enqueue a credentialed rebuild, and report initializing so
# the front-end polls to recovery — never surface the bare error.


def test_messages_heals_and_reports_initializing_when_container_gone(app: Flask, monkeypatch) -> None:
    from core.agent_sdk.exceptions import RunnerContainerGone
    from models.agent_app_instance import AppInstanceStatus

    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready", generation=3)
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    node_client = Mock()
    node_client.inject_message = Mock(side_effect=RunnerContainerGone("app-1"))
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )
    rebuild = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.refresh_agent_app_instance_config_task.delay",
        rebuild,
    )

    api = PreviewSessionMessagesApi()
    valid = {"client_message_id": SESSION_ID, "text": "hi", "files": []}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/messages", method="POST", json=valid
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    service.transition.assert_called_once_with("app-1", AppInstanceStatus.UNAVAILABLE, generation=3)
    rebuild.assert_called_once_with("app-1")


def test_stop_heals_and_reports_initializing_when_container_gone(app: Flask, monkeypatch) -> None:
    from core.agent_sdk.exceptions import RunnerContainerGone
    from models.agent_app_instance import AppInstanceStatus

    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready", generation=5)
    service = Mock()
    # stop uses _resolve_serviceable (require_serviceable=True) → returns resolved.
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    node_client = Mock()
    node_client.stop = Mock(side_effect=RunnerContainerGone("app-1"))
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )
    rebuild = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.refresh_agent_app_instance_config_task.delay",
        rebuild,
    )

    api = PreviewSessionStopApi()
    payload = {"client_message_id": SESSION_ID}
    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/stop", method="POST", json=payload
    ):
        with pytest.raises(AppInstanceInitializingHTTPError):
            unwrap(api.post)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    service.transition.assert_called_once_with("app-1", AppInstanceStatus.UNAVAILABLE, generation=5)
    rebuild.assert_called_once_with("app-1")


def test_detail_heals_and_reports_initializing_when_container_gone(app: Flask, monkeypatch) -> None:
    # The detail probe is the front-end's main self-heal channel: on RunnerContainerGone
    # it flips UNAVAILABLE + rebuilds + returns a 200-body initializing (NOT a raise),
    # so the polling probe converges to ready once the credentialed rebuild lands.
    from core.agent_sdk.exceptions import RunnerContainerGone
    from models.agent_app_instance import AppInstanceStatus

    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.resolve_preview_app_id",
        Mock(return_value="app-1"),
    )
    resolved = SimpleNamespace(app_id="app-1", node_id="node-a", status="ready", generation=7)
    service = Mock()
    service.resolve_for_request = Mock(return_value=resolved)
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_instance_service",
        Mock(return_value=service),
    )
    node_client = Mock()
    node_client.get_messages = Mock(side_effect=RunnerContainerGone("app-1"))
    monkeypatch.setattr(
        "controllers.console.agent.preview_sessions.build_node_client",
        Mock(return_value=(node_client, "node-a")),
    )
    rebuild = Mock()
    monkeypatch.setattr(
        "tasks.create_agent_app_instance_task.refresh_agent_app_instance_config_task.delay",
        rebuild,
    )

    api = PreviewSessionDetailApi()
    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}", method="GET"):
        body, status = unwrap(api.get)(api, current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID)
    assert status == 200
    assert body["instance_status"] == "initializing"
    assert body["messages"] == []
    service.transition.assert_called_once_with("app-1", AppInstanceStatus.UNAVAILABLE, generation=7)
    rebuild.assert_called_once_with("app-1")

"""NodeSessionGateway delete / delete_many / run_statuses mapping tests."""

from __future__ import annotations

from unittest.mock import Mock

import httpx
import pytest

from core.agent_sdk.adapters.node_session_gateway import NodeSessionGateway
from core.agent_sdk.application.session_management.contracts import RunStatus
from core.agent_sdk.application.session_management.errors import RuntimeUnavailable
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


def _key() -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-a", role=RuntimeRole.PREVIEW)


def _http_error(status: int, code: str) -> httpx.HTTPStatusError:
    request = httpx.Request("DELETE", "http://node/sessions/s1")
    response = httpx.Response(status, json={"code": code}, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def test_delete_maps_busy() -> None:
    client = Mock()
    client.delete_session.side_effect = _http_error(409, "session_busy")
    assert NodeSessionGateway(client).delete(_key(), "s1") == "busy"


def test_delete_maps_failed() -> None:
    client = Mock()
    client.delete_session.side_effect = _http_error(500, "session_delete_failed")
    assert NodeSessionGateway(client).delete(_key(), "s1") == "failed"


def test_delete_maps_success() -> None:
    client = Mock()
    client.delete_session.return_value = {"deleted": True}
    assert NodeSessionGateway(client).delete(_key(), "s1") == "deleted"


def test_delete_unreachable_raises_runtime_unavailable() -> None:
    client = Mock()
    client.delete_session.side_effect = httpx.RequestError("unreachable")
    with pytest.raises(RuntimeUnavailable):
        NodeSessionGateway(client).delete(_key(), "s1")


def test_delete_many_returns_lists() -> None:
    client = Mock()
    client.delete_sessions.return_value = {"deleted": ["s1"], "busy": ["s2"]}
    assert NodeSessionGateway(client).delete_many(_key(), ["s1", "s2"]) == {"deleted": ["s1"], "busy": ["s2"]}


def test_delete_many_unreachable_raises_runtime_unavailable() -> None:
    client = Mock()
    client.delete_sessions.side_effect = httpx.RequestError("unreachable")
    with pytest.raises(RuntimeUnavailable):
        NodeSessionGateway(client).delete_many(_key(), ["s1"])


def test_delete_many_http_error_raises_runtime_unavailable() -> None:
    client = Mock()
    client.delete_sessions.side_effect = _http_error(504, "gateway_timeout")
    with pytest.raises(RuntimeUnavailable):
        NodeSessionGateway(client).delete_many(_key(), ["s1"])


def test_run_statuses_maps_to_run_status() -> None:
    client = Mock()
    client.session_run_statuses.return_value = {"s1": "running", "s2": "idle"}
    assert NodeSessionGateway(client).run_statuses(_key(), ["s1", "s2"]) == {
        "s1": RunStatus.RUNNING,
        "s2": RunStatus.IDLE,
    }


def test_run_statuses_failure_returns_empty() -> None:
    client = Mock()
    client.session_run_statuses.side_effect = RuntimeError("boom")
    assert NodeSessionGateway(client).run_statuses(_key(), ["s1"]) == {}

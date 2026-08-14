from inspect import unwrap
from unittest.mock import Mock

import pytest
from flask import Flask
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import (
    AgentConfigNotReadyHTTPError,
    UnsupportedRuntimeConfigHTTPError,
)
from controllers.console.agent.roster import (
    RosterAgentComposerApi,
    RosterAgentDetailApi,
    RosterAgentListApi,
)
from services.agent_roster_service import (
    AgentConfigNotReadyError,
    UnsupportedRuntimeConfigError,
)


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def test_roster_routes_are_registered_under_agent_id() -> None:
    assert _urls_for(RosterAgentListApi) == {"/agent"}
    assert _urls_for(RosterAgentDetailApi) == {"/agent/<uuid:agent_id>"}
    assert _urls_for(RosterAgentComposerApi) == {"/agent/<uuid:agent_id>/composer"}


def test_get_agent_list_returns_pagination_shape(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.list_roster_agents",
        Mock(return_value=([], False)),
    )
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent?page=1&limit=30"):
        body, status = unwrap(api.get)(api, current_user=current_user)

    assert status == 200
    assert "data" in body
    assert "has_more" in body
    assert body["has_more"] is False


def test_get_agent_list_scopes_to_server_side_tenant(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    list_agents = Mock(return_value=([], False))
    monkeypatch.setattr("controllers.console.agent.roster.list_roster_agents", list_agents)
    api = RosterAgentListApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    # A hostile client tries to pass a foreign tenant/app id; it must be ignored.
    with app.test_request_context("/agent?tenant_id=tenant-b&app_id=evil"):
        unwrap(api.get)(api, current_user=current_user)

    assert list_agents.call_args.kwargs["tenant_id"] == "tenant-a"
    assert list_agents.call_args.kwargs["account_id"] == "acc-1"


def test_get_agent_detail_cross_tenant_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.get_roster_agent",
        Mock(return_value=None),
    )
    api = RosterAgentDetailApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-b")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_get_composer_missing_agent_is_not_found(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.get_composer",
        Mock(return_value=None),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer"):
        with pytest.raises(NotFound):
            unwrap(api.get)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")


def test_put_composer_not_ready_returns_422(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(side_effect=AgentConfigNotReadyError("model provider and model are required")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": "hi"}}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(AgentConfigNotReadyHTTPError) as exc_info:
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "agent_config_not_ready"


def test_put_composer_unsupported_config_returns_422(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "controllers.console.agent.roster.save_composer",
        Mock(side_effect=UnsupportedRuntimeConfigError("extra field not allowed")),
    )
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    payload = {"variant": "agent_app", "agent_soul": {"unknown": True}}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        with pytest.raises(UnsupportedRuntimeConfigHTTPError) as exc_info:
            unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert exc_info.value.code == 422
    assert exc_info.value.error_code == "unsupported_runtime_config"


def test_put_composer_success_passes_soul_and_account(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    save = Mock(return_value={"snapshot_id": "snap-1", "version": 3, "runtime_ready": True})
    monkeypatch.setattr("controllers.console.agent.roster.save_composer", save)
    api = RosterAgentComposerApi()
    current_user = Mock(id="acc-1", current_tenant_id="tenant-a")
    soul = {"prompt": {"system_prompt": "hi"}}
    payload = {"variant": "agent_app", "agent_soul": soul}

    with app.test_request_context("/agent/00000000-0000-0000-0000-000000000001/composer", method="PUT", json=payload):
        body, status = unwrap(api.put)(api, current_user=current_user, agent_id="00000000-0000-0000-0000-000000000001")

    assert status == 200
    assert body == {"snapshot_id": "snap-1", "version": 3, "runtime_ready": True}
    assert save.call_args.kwargs["tenant_id"] == "tenant-a"
    assert save.call_args.kwargs["account_id"] == "acc-1"
    assert save.call_args.kwargs["soul"] == soul

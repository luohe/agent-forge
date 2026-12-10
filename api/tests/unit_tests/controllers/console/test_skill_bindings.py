"""Skill bindings / packages Console 路由与薄 controller 单测。"""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from flask import Flask

from controllers.console import console_ns
from controllers.console.agent.skill_bindings import (
    AgentSkillBindingItemApi,
    AgentSkillBindingsApi,
    AgentSkillBindingSyncApi,
    AgentSkillBindingUploadApi,
)
from controllers.console.workspace.skill_packages import (
    WorkspaceSkillPackagesApi,
    WorkspaceSkillPackageVersionApi,
)


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def test_skill_binding_routes_registered() -> None:
    assert _urls_for(AgentSkillBindingsApi) == {"/agent/<uuid:agent_id>/skill-bindings"}
    assert _urls_for(AgentSkillBindingUploadApi) == {"/agent/<uuid:agent_id>/skill-bindings/upload"}
    assert _urls_for(AgentSkillBindingItemApi) == {
        "/agent/<uuid:agent_id>/skill-bindings/<string:source_type>/<string:source_ref>"
    }
    assert _urls_for(AgentSkillBindingSyncApi) == {
        "/agent/<uuid:agent_id>/skill-bindings/<string:source_type>/<string:source_ref>/sync"
    }
    assert _urls_for(WorkspaceSkillPackagesApi) == {"/workspaces/current/skill-packages"}
    assert _urls_for(WorkspaceSkillPackageVersionApi) == {
        "/workspaces/current/skill-packages/versions/<uuid:package_version_id>"
    }


def test_list_bindings_returns_data_envelope(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    from controllers.console.agent import skill_bindings as skill_bindings_mod

    session = MagicMock()
    session_cm = MagicMock()
    session_cm.__enter__.return_value = session
    session_cm.__exit__.return_value = None
    monkeypatch.setattr(skill_bindings_mod.session_factory, "create_session", lambda: session_cm)

    service = MagicMock()
    service.list_bindings.return_value = [{"source_ref": "35316"}]
    monkeypatch.setattr(skill_bindings_mod, "SkillPackageService", lambda _session: service)

    current_user = SimpleNamespace(current_tenant_id="tenant-1", id="user-1")
    agent_id = UUID("00000000-0000-0000-0000-000000000001")

    with app.test_request_context(f"/console/api/agent/{agent_id}/skill-bindings"):
        response, status = unwrap(AgentSkillBindingsApi.get)(
            AgentSkillBindingsApi(),
            current_user,
            agent_id,
        )

    assert status == 200
    assert response == {"data": [{"source_ref": "35316"}]}
    service.list_bindings.assert_called_once_with(tenant_id="tenant-1", agent_id=str(agent_id))


def test_list_packages_passes_unbound_filter(app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
    from controllers.console.workspace import skill_packages as skill_packages_mod

    session = MagicMock()
    session_cm = MagicMock()
    session_cm.__enter__.return_value = session
    session_cm.__exit__.return_value = None
    monkeypatch.setattr(skill_packages_mod.session_factory, "create_session", lambda: session_cm)

    service = MagicMock()
    service.list_packages.return_value = [{"id": "pkg-1"}]
    monkeypatch.setattr(skill_packages_mod, "SkillPackageService", lambda _session: service)

    current_user = SimpleNamespace(current_tenant_id="tenant-1", id="user-1")
    with app.test_request_context(
        "/console/api/workspaces/current/skill-packages?source_type=upload&unbound_for_agent=agent-1"
    ):
        response, status = unwrap(WorkspaceSkillPackagesApi.get)(
            WorkspaceSkillPackagesApi(),
            current_user,
        )

    assert status == 200
    assert response == {"data": [{"id": "pkg-1"}]}
    service.list_packages.assert_called_once_with(
        tenant_id="tenant-1",
        source_type="upload",
        unbound_for_agent="agent-1",
    )

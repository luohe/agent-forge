"""Unit tests for refresh_agent_app_instance_config_task (rebuild on config save).

Companion to create_agent_app_instance_task: when an agent's config is saved, the
running container must be rebuilt so the new snapshot's env takes effect. The task
body is driven directly (``.run``) with the provisioning service and tenant
resolver faked. What is asserted is the task's own policy: it re-derives the
tenant from app_id, delegates to ``refresh_config``, skips a deleted app, and
never lets a rebuild failure escape as an unhandled retry storm.
"""

from __future__ import annotations

import pytest

from services.agent_node_scheduler import NoAvailableNode


def test_refresh_task_uses_agent_app_queue() -> None:
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    assert refresh_agent_app_instance_config_task.queue == "agent_app"


def test_refresh_task_rebuilds_with_resolved_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    calls: list[str] = []

    class _Service:
        def refresh_config(self, *, app_id: str):
            calls.append(app_id)

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    refresh_agent_app_instance_config_task.run("app-1")

    assert calls == ["app-1"]


def test_refresh_task_skips_deleted_app(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    called = False

    class _Service:
        def refresh_config(self, *, app_id: str):
            nonlocal called
            called = True

    # App deleted between save and task execution → tenant resolves to None.
    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: None)
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    refresh_agent_app_instance_config_task.run("gone")

    assert called is False


def test_refresh_task_swallows_no_available_node(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    class _Service:
        def refresh_config(self, *, app_id: str):
            raise NoAvailableNode("no node")

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    # Must not raise: no online node now → the next lazy trigger/preview rebuilds.
    refresh_agent_app_instance_config_task.run("app-1")

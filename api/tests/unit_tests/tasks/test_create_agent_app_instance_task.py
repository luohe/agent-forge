"""Unit tests for create_agent_app_instance_task (async App instance provisioning).

The task body is driven directly (``.run``) with the provisioning service and the
tenant resolver faked, so node scheduling / DB / Redis are not touched. What is
asserted is the task's own policy: it re-derives the tenant from app_id, swallows
``NoAvailableNode`` (non-blocking), and skips a deleted app.
"""

from __future__ import annotations

import pytest

from services.agent_node_scheduler import NoAvailableNode


def test_task_uses_agent_app_queue() -> None:
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    assert create_agent_app_instance_task.queue == "agent_app"


def test_task_provisions_with_resolved_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    calls: list[tuple[str, str]] = []

    class _Service:
        def create_instance(self, *, app_id: str, tenant_id: str):
            calls.append((app_id, tenant_id))

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    create_agent_app_instance_task.run("app-1")

    # tenant is taken from the trusted resolver, not from the payload.
    assert calls == [("app-1", "tenant-9")]


def test_task_swallows_no_available_node(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    class _Service:
        def create_instance(self, *, app_id: str, tenant_id: str):
            raise NoAvailableNode("no node")

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    # Non-blocking: no node right now must not raise (a later lazy trigger retries).
    create_agent_app_instance_task.run("app-1")


def test_task_skips_when_app_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    built = False

    def _build():
        nonlocal built
        built = True
        raise AssertionError("service must not be built for a missing app")

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: None)
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", _build)

    create_agent_app_instance_task.run("gone")

    assert built is False

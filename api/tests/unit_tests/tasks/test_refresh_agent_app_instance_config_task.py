"""Unit tests for refresh_agent_app_instance_config_task (rebuild on config save).

Companion to create_agent_app_instance_task: when an agent's config is saved, the
running container must be rebuilt so the new snapshot's env takes effect. The task
body is driven directly (``.run``) with the provisioning service and tenant
resolver faked. What is asserted is the task's own policy: it re-derives the
tenant from app_id, delegates to ``refresh_config``, skips a deleted app, and
never lets a rebuild failure escape as an unhandled retry storm.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from services.agent_node_scheduler import NoAvailableNode


@pytest.fixture(autouse=True)
def _node_serving_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module

    monkeypatch.setattr(task_module, "_app_in_maintenance", Mock(return_value=False), raising=False)


def test_queue_refresh_collapses_duplicate_enqueues(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from extensions.ext_redis import redis_client
    from tasks.create_agent_app_instance_task import queue_agent_app_instance_refresh

    delay = Mock()
    monkeypatch.setattr(task_module.refresh_agent_app_instance_config_task, "delay", delay)
    redis_client.set.side_effect = [True, None]

    assert queue_agent_app_instance_refresh("app-1", "published") is True
    assert queue_agent_app_instance_refresh("app-1", "published") is False

    delay.assert_called_once_with("app-1", "published")
    redis_client.set.assert_called_with("agent_app_instance_rebuild:app-1:published", "1", nx=True, ex=120)


def test_queue_refresh_releases_slot_when_enqueue_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from extensions.ext_redis import redis_client
    from tasks.create_agent_app_instance_task import queue_agent_app_instance_refresh

    delay = Mock(side_effect=RuntimeError("broker down"))
    monkeypatch.setattr(task_module.refresh_agent_app_instance_config_task, "delay", delay)
    redis_client.set.side_effect = None
    redis_client.set.return_value = True

    with pytest.raises(RuntimeError, match="broker down"):
        queue_agent_app_instance_refresh("app-1", "preview")

    redis_client.delete.assert_called_once_with("agent_app_instance_rebuild:app-1:preview")


def test_refresh_task_releases_rebuild_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from extensions.ext_redis import redis_client
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    class _Service:
        def refresh_config(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            return None

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    refresh_agent_app_instance_config_task.run("app-1", "published")

    redis_client.delete.assert_called_once_with("agent_app_instance_rebuild:app-1:published")


def test_refresh_task_uses_agent_app_queue() -> None:
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    assert refresh_agent_app_instance_config_task.queue == "agent_app"


def test_refresh_task_rebuilds_with_resolved_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    calls: list[tuple[str, str, RuntimeRole]] = []

    class _Service:
        def refresh_config(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            calls.append((app_id, tenant_id, runtime_role))

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    refresh_agent_app_instance_config_task.run("app-1")

    # tenant is re-derived from the trusted apps row; an app-only payload (legacy /
    # rolling-deploy shim) defaults to preview.
    assert calls == [("app-1", "tenant-9", RuntimeRole.PREVIEW)]


def test_refresh_task_rebuilds_published_role(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    calls: list[tuple[str, str, RuntimeRole]] = []

    class _Service:
        def refresh_config(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            calls.append((app_id, tenant_id, runtime_role))

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    refresh_agent_app_instance_config_task.run("app-1", "published")

    assert calls == [("app-1", "tenant-9", RuntimeRole.PUBLISHED)]


def test_refresh_task_skips_container_rebuild_while_node_is_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from extensions.ext_redis import redis_client
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    service = Mock()
    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "_app_in_maintenance", Mock(return_value=True), raising=False)
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", Mock(return_value=service))

    refresh_agent_app_instance_config_task.run("app-1", "published")

    service.refresh_config.assert_not_called()
    redis_client.delete.assert_called_once_with("agent_app_instance_rebuild:app-1:published")


def test_refresh_task_skips_deleted_app(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import refresh_agent_app_instance_config_task

    called = False

    class _Service:
        def refresh_config(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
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
        def refresh_config(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            raise NoAvailableNode("no node")

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    # Must not raise: no online node now → the next lazy trigger/preview rebuilds.
    refresh_agent_app_instance_config_task.run("app-1")

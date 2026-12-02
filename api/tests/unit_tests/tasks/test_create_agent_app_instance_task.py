"""Unit tests for create_agent_app_instance_task (async App instance provisioning).

The task body is driven directly (``.run``) with the provisioning service and the
tenant resolver faked, so node scheduling / DB / Redis are not touched. What is
asserted is the task's own policy: it re-derives the tenant from app_id, swallows
``NoAvailableNode`` (non-blocking), and skips a deleted app.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from services.agent_app_instance_service import RuntimeLifecycleOperation
from services.agent_node_scheduler import NoAvailableNode


@pytest.fixture(autouse=True)
def _node_serving_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module

    monkeypatch.setattr(task_module, "_app_in_maintenance", Mock(return_value=False), raising=False)


def test_task_uses_agent_app_queue() -> None:
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    assert create_agent_app_instance_task.queue == "agent_app"


def test_task_provisions_with_resolved_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    calls: list[tuple[str, str, RuntimeRole]] = []

    class _Service:
        def create_instance(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            calls.append((app_id, tenant_id, runtime_role))

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    create_agent_app_instance_task.run("app-1")

    # tenant is taken from the trusted resolver, not from the payload; an app-only
    # payload (legacy / rolling-deploy shim) defaults to the preview role.
    assert calls == [("app-1", "tenant-9", RuntimeRole.PREVIEW)]


def test_task_provisions_published_role(monkeypatch: pytest.MonkeyPatch) -> None:
    # An explicit published dispatch must reach create_instance as PUBLISHED, so a
    # published provision never silently lands on the preview container.
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    calls: list[tuple[str, str, RuntimeRole]] = []

    class _Service:
        def create_instance(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
            calls.append((app_id, tenant_id, runtime_role))

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", lambda: _Service())

    create_agent_app_instance_task.run("app-1", "published")

    assert calls == [("app-1", "tenant-9", RuntimeRole.PUBLISHED)]


def test_task_skips_container_provision_while_node_is_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    service = Mock()
    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "_app_in_maintenance", Mock(return_value=True), raising=False)
    monkeypatch.setattr(task_module, "build_provisioning_instance_service", Mock(return_value=service))

    create_agent_app_instance_task.run("app-1", "published")

    service.create_instance.assert_not_called()


def test_task_swallows_no_available_node(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from tasks.create_agent_app_instance_task import create_agent_app_instance_task

    class _Service:
        def create_instance(self, *, app_id: str, tenant_id: str, runtime_role: RuntimeRole):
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


# --- resolve_runtime_env: config → container env (第二期配置注入接线) -----------


def _agent_config(**sdk_kwargs):
    from models.agent_config_entities import (
        AgentSoulConfig,
        AgentSoulModelConfig,
        AgentSoulPromptConfig,
        AgentSoulSdkConfig,
    )

    return AgentSoulConfig(
        model=AgentSoulModelConfig(
            plugin_id="langgenius/anthropic", model_provider="anthropic", model="claude-opus-4-5"
        ),
        prompt=AgentSoulPromptConfig(system_prompt="You are a payroll expert."),
        sdk=AgentSoulSdkConfig(**sdk_kwargs),
    )


def test_resolve_runtime_env_contains_no_provider_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from core.agent_sdk.config_injection import RUNTIME_ENV_MODEL

    monkeypatch.setattr(task_module, "_load_desired_config", lambda app_id, tenant_id, runtime_role: _desired())
    env = task_module.resolve_runtime_env(app_id="app-1", tenant_id="tenant-1")
    assert env is not None
    assert env[RUNTIME_ENV_MODEL] == "claude-opus-4-5"
    assert "ANTHROPIC_API_KEY" not in env
    assert "ANTHROPIC_AUTH_TOKEN" not in env
    assert "ANTHROPIC_BASE_URL" not in env


def _desired(agent_id="agent-1", snapshot_id="snap-1", version=7):
    from services.agent_runtime_resolver import DesiredAgentConfig

    config = _agent_config()
    return DesiredAgentConfig(
        source_kind="draft",
        source_id=snapshot_id,
        version=str(version),
        config=config,
        config_dict=config.model_dump(mode="json"),
        transitional=True,
    )


def _operation(*, is_current=lambda: True) -> RuntimeLifecycleOperation:
    return RuntimeLifecycleOperation(
        instance_id="instance-1",
        key=RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW),
        tenant_id="tenant-9",
        node_id="node-a",
        generation=1,
        is_current=is_current,
    )


def test_resolve_applied_config_fingerprints_the_active_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    # The applied config identity must fingerprint the SAME dict the resolver
    # fingerprints (snapshot.config_snapshot_dict) with the SAME shared function,
    # so applied == desired for an unchanged config.
    import tasks.create_agent_app_instance_task as task_module
    from core.agent_sdk.application.session_runtime.config_fingerprint import config_fingerprint

    desired = _desired()
    monkeypatch.setattr(task_module, "_load_desired_config", lambda app_id, tenant_id, runtime_role: desired)

    applied = task_module.resolve_applied_config(app_id="app-1", tenant_id="tenant-9")

    assert applied is not None
    assert applied.source_kind == "draft"
    assert applied.source_id == "snap-1"
    assert applied.fingerprint == config_fingerprint(desired.config_dict)


def test_resolve_applied_config_is_independent_of_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    # Credential resolution failure yields a bare ensure (runtime_env=None), but
    # the config still EXISTS, so the applied fingerprint must still be written.
    # If it went None here, applied(None) != desired(non-None) would loop forever.
    import tasks.create_agent_app_instance_task as task_module

    monkeypatch.setattr(task_module, "_load_desired_config", lambda app_id, tenant_id, runtime_role: _desired())

    applied = task_module.resolve_applied_config(app_id="app-1", tenant_id="tenant-9")

    assert applied is not None
    assert applied.fingerprint  # present regardless of credential outcome


def test_resolve_applied_config_returns_none_without_active_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module

    monkeypatch.setattr(task_module, "_load_desired_config", lambda app_id, tenant_id, runtime_role: None)

    assert task_module.resolve_applied_config(app_id="app-1", tenant_id="tenant-9") is None


def test_node_ensure_returns_applied_config_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    # The node_ensure closure must hand the applied config identity back to the
    # service so finalize can write it onto the instance row.
    import tasks.create_agent_app_instance_task as task_module
    from services.agent_app_instance_service import AppliedConfigIdentity

    identity = AppliedConfigIdentity(source_kind="active_snapshot", source_id="snap-1", fingerprint="a" * 64)

    class _FakeClient:
        def ensure(self, key, **kwargs):
            pass

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(
        task_module,
        "resolve_provisioning_config",
        lambda *, app_id, tenant_id, runtime_role: task_module.ResolvedProvisioningConfig(None, identity),
    )

    node_ensure = task_module._make_node_ensure(client_factory=lambda node_id: _FakeClient())
    result = node_ensure(_operation())

    assert result == identity


def test_node_ensure_returns_none_when_no_config(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module

    class _FakeClient:
        def ensure(self, key, **kwargs):
            pass

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(
        task_module,
        "resolve_provisioning_config",
        lambda *, app_id, tenant_id, runtime_role: task_module.ResolvedProvisioningConfig(None, None),
    )

    node_ensure = task_module._make_node_ensure(client_factory=lambda node_id: _FakeClient())
    result = node_ensure(_operation())

    assert result is None


def test_node_ensure_returns_none_for_stale_operation(monkeypatch: pytest.MonkeyPatch) -> None:
    # A stale operation must skip both the client side effect and the fingerprint.
    import tasks.create_agent_app_instance_task as task_module

    node_ensure = task_module._make_node_ensure(client_factory=Mock())
    assert node_ensure(_operation(is_current=lambda: False)) is None

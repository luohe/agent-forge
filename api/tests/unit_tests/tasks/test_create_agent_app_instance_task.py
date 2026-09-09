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


def test_resolve_runtime_env_builds_env_from_config_and_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from core.agent_sdk.config_injection import RUNTIME_ENV_MODEL
    from core.agent_sdk.credentials import AnthropicRuntimeCredentials

    monkeypatch.setattr(task_module, "_load_agent_config", lambda app_id, tenant_id: _agent_config())
    monkeypatch.setattr(
        task_module,
        "_resolve_credentials",
        lambda tenant_id, model_config: AnthropicRuntimeCredentials(
            api_key="sk-tenant", api_url="https://proxy.internal"
        ),
    )

    env = task_module.resolve_runtime_env(app_id="app-1", tenant_id="tenant-9")

    assert env is not None
    assert env[RUNTIME_ENV_MODEL] == "claude-opus-4-5"
    assert env["ANTHROPIC_API_KEY"] == "sk-tenant"
    assert env["ANTHROPIC_BASE_URL"] == "https://proxy.internal"


def test_resolve_runtime_env_builds_bearer_env_for_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    """A compatible-gateway credential (auth_token) injects ANTHROPIC_AUTH_TOKEN, not API_KEY."""
    import tasks.create_agent_app_instance_task as task_module
    from core.agent_sdk.credentials import AnthropicRuntimeCredentials

    monkeypatch.setattr(task_module, "_load_agent_config", lambda app_id, tenant_id: _agent_config())
    monkeypatch.setattr(
        task_module,
        "_resolve_credentials",
        lambda tenant_id, model_config: AnthropicRuntimeCredentials(
            auth_token="gw-token", api_url="http://llm-gw.jd.local/anthropic"
        ),
    )

    env = task_module.resolve_runtime_env(app_id="app-1", tenant_id="tenant-9")

    assert env is not None
    assert env["ANTHROPIC_AUTH_TOKEN"] == "gw-token"
    assert "ANTHROPIC_API_KEY" not in env
    assert env["ANTHROPIC_BASE_URL"] == "http://llm-gw.jd.local/anthropic"


def test_resolve_runtime_env_returns_none_when_no_config(monkeypatch: pytest.MonkeyPatch) -> None:
    # An app with no runnable active snapshot must not block provisioning: fall
    # back to a bare ensure (first-phase behavior) rather than raising.
    import tasks.create_agent_app_instance_task as task_module

    monkeypatch.setattr(task_module, "_load_agent_config", lambda app_id, tenant_id: None)

    assert task_module.resolve_runtime_env(app_id="app-1", tenant_id="tenant-9") is None


def test_resolve_runtime_env_returns_none_when_credentials_unresolved(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module
    from core.agent_sdk.exceptions import CredentialNotFoundError

    def _raise(tenant_id, model_config):
        raise CredentialNotFoundError("no key")

    monkeypatch.setattr(task_module, "_load_agent_config", lambda app_id, tenant_id: _agent_config())
    monkeypatch.setattr(task_module, "_resolve_credentials", _raise)

    # A missing credential must not crash provisioning; container cold-starts with
    # its node-level fallback env, and the readiness gate surfaces the config gap.
    assert task_module.resolve_runtime_env(app_id="app-1", tenant_id="tenant-9") is None


def _operation(*, is_current=lambda: True) -> RuntimeLifecycleOperation:
    return RuntimeLifecycleOperation(
        instance_id="instance-1",
        key=RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW),
        tenant_id="tenant-9",
        node_id="node-a",
        generation=1,
        local_data_path="/data/agent-apps/app-1",
        is_current=is_current,
    )


def test_node_ensure_forwards_resolved_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # The provisioning node_ensure closure must pass the resolved per-agent env to
    # NodeAgentClient.ensure, so config actually reaches container create time.
    import tasks.create_agent_app_instance_task as task_module

    captured: dict[str, object] = {}

    class _FakeClient:
        def ensure(self, key, **kwargs):
            captured["key"] = key
            captured.update(kwargs)

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: "tenant-9")
    monkeypatch.setattr(task_module, "resolve_runtime_env", lambda *, app_id, tenant_id: {"AGENT_RUNNER_MODEL": "m"})

    node_ensure = task_module._make_node_ensure(client_factory=lambda node_id: _FakeClient())
    node_ensure(_operation())

    assert captured == {
        "key": RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW),
        "instance_id": "instance-1",
        "generation": 1,
        "local_data_path": "/data/agent-apps/app-1",
        "runtime_env": {"AGENT_RUNNER_MODEL": "m"},
    }


def test_node_ensure_skips_stale_operation_before_client_side_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    import tasks.create_agent_app_instance_task as task_module

    client_factory = Mock()
    node_ensure = task_module._make_node_ensure(client_factory=client_factory)

    node_ensure(_operation(is_current=lambda: False))

    client_factory.assert_not_called()


def test_node_recreate_skips_stale_operation_before_client_side_effect() -> None:
    import tasks.create_agent_app_instance_task as task_module

    client_factory = Mock()
    node_recreate = task_module._make_node_recreate(client_factory=client_factory)

    node_recreate(_operation(is_current=lambda: False))

    client_factory.assert_not_called()


def test_node_ensure_bare_when_tenant_unresolved(monkeypatch: pytest.MonkeyPatch) -> None:
    # App deleted between provision enqueue and ensure: no tenant → bare ensure,
    # never a crash (the row/app is gone, provisioning should degrade quietly).
    import tasks.create_agent_app_instance_task as task_module

    captured: dict[str, object] = {}

    class _FakeClient:
        def ensure(self, key, **kwargs):
            captured["runtime_env"] = kwargs["runtime_env"]

    monkeypatch.setattr(task_module, "_resolve_tenant_id", lambda app_id: None)

    node_ensure = task_module._make_node_ensure(client_factory=lambda node_id: _FakeClient())
    node_ensure(_operation())

    assert captured["runtime_env"] is None

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    InstanceBinding,
    ResolvedRuntimeIdentity,
    RuntimeRole,
)
from services.agent_runtime_instance_adapter import AgentRuntimeInstanceAdapter


def _identity() -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="tenant-a",
        app_id="app-a",
        agent_id="agent-a",
        config_identity=ConfigIdentity(
            role=RuntimeRole.PREVIEW,
            source_kind="active_snapshot",
            source_id="snapshot-a",
            version="1",
            fingerprint="fingerprint-a",
            transitional=True,
        ),
    )


def test_resolve_maps_trusted_instance_binding() -> None:
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    service.get_instance.return_value = SimpleNamespace(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        runtime_role=RuntimeRole.PREVIEW,
        node_id="node-a",
        status="ready",
        generation=2,
        applied_config_source_kind="active_snapshot",
        applied_config_source_id="snapshot-a",
        applied_config_fingerprint="fingerprint-a",
        local_data_path="/data/agent-apps/preview/app-a",
        fault_code=None,
    )
    adapter = AgentRuntimeInstanceAdapter(
        service=service,
        provision=Mock(),
        rebuild=Mock(),
    )

    assert adapter.resolve(_identity()) == InstanceBinding(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        role=RuntimeRole.PREVIEW,
        node_id="node-a",
        status="ready",
        generation=2,
        applied_config_source_kind="active_snapshot",
        applied_config_source_id="snapshot-a",
        applied_config_fingerprint="fingerprint-a",
        local_data_path="/data/agent-apps/preview/app-a",
    )
    service.get_instance.assert_called_once_with(
        "app-a",
        runtime_role=RuntimeRole.PREVIEW,
        tenant_id="tenant-a",
    )


def test_resolve_selects_published_role() -> None:
    identity = _identity().model_copy(
        update={
            "config_identity": _identity().config_identity.model_copy(
                update={"role": RuntimeRole.PUBLISHED, "source_kind": "frozen_snapshot"}
            )
        }
    )
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    service.get_instance.return_value = SimpleNamespace(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        runtime_role=RuntimeRole.PUBLISHED,
        node_id="node-published",
        status="ready",
        generation=4,
        applied_config_source_kind="frozen_snapshot",
        applied_config_source_id="snapshot-published",
        applied_config_fingerprint="published-fingerprint",
        local_data_path="/data/agent-apps/published/app-a",
        fault_code=None,
    )
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=Mock(), rebuild=Mock())

    binding = adapter.resolve(identity)

    assert binding is not None
    assert binding.role is RuntimeRole.PUBLISHED
    assert binding.applied_config_fingerprint == "published-fingerprint"
    service.get_instance.assert_called_once_with(
        "app-a",
        runtime_role=RuntimeRole.PUBLISHED,
        tenant_id="tenant-a",
    )


def test_mark_unavailable_is_generation_fenced() -> None:
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    service.transition.return_value = False
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=Mock(), rebuild=Mock())
    binding = InstanceBinding(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status="ready",
        generation=7,
    )

    assert adapter.mark_unavailable(binding) is False
    service.transition.assert_called_once()
    assert service.transition.call_args.kwargs == {
        "generation": 7,
        "instance_id": "instance-a",
        "runtime_role": RuntimeRole.PREVIEW,
    }


def test_resolve_maps_offline_node_to_maintenance_for_both_roles() -> None:
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    service.get_instance.return_value = SimpleNamespace(
        instance_id="instance-a",
        app_id="app-a",
        tenant_id="tenant-a",
        runtime_role=RuntimeRole.PUBLISHED,
        node_id="node-a",
        status="unavailable",
        generation=2,
        applied_config_source_kind="frozen_snapshot",
        applied_config_source_id="snapshot-a",
        applied_config_fingerprint="fingerprint-a",
        local_data_path="/data/agent-apps/published/app-a",
        fault_code=None,
    )
    service.is_app_in_maintenance.return_value = True
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=Mock(), rebuild=Mock())

    binding = adapter.resolve(_identity())

    assert binding is not None
    assert binding.status == "maintenance"
    service.is_app_in_maintenance.assert_called_once_with("app-a")


def test_offline_node_skips_provision_and_rebuild_dispatch() -> None:
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    service.is_app_in_maintenance.return_value = True
    provision = Mock()
    rebuild = Mock()
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=provision, rebuild=rebuild)

    adapter.request_provision(_identity())
    adapter.request_rebuild(_identity())

    provision.assert_not_called()
    rebuild.assert_not_called()


def test_lifecycle_dispatch_forwards_trusted_role() -> None:
    # The dispatch must carry the resolved role so a provision/rebuild lands on the
    # role's own container, never silently on preview. app_id + role together.
    provision = Mock()
    rebuild = Mock()
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=provision, rebuild=rebuild)

    adapter.request_provision(_identity())
    adapter.request_rebuild(_identity())

    provision.assert_called_once_with("app-a", RuntimeRole.PREVIEW)
    rebuild.assert_called_once_with("app-a", RuntimeRole.PREVIEW)


def test_lifecycle_dispatch_forwards_published_role() -> None:
    published = _identity().model_copy(
        update={
            "config_identity": _identity().config_identity.model_copy(
                update={"role": RuntimeRole.PUBLISHED, "source_kind": "frozen_snapshot"}
            )
        }
    )
    provision = Mock()
    rebuild = Mock()
    service = Mock()
    service.is_app_in_maintenance.return_value = False
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=provision, rebuild=rebuild)

    adapter.request_provision(published)
    adapter.request_rebuild(published)

    provision.assert_called_once_with("app-a", RuntimeRole.PUBLISHED)
    rebuild.assert_called_once_with("app-a", RuntimeRole.PUBLISHED)

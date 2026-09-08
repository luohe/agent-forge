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
    service.get_instance.return_value = SimpleNamespace(
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status="ready",
        generation=2,
    )
    adapter = AgentRuntimeInstanceAdapter(
        service=service,
        provision=Mock(),
        rebuild=Mock(),
    )

    assert adapter.resolve(_identity()) == InstanceBinding(
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status="ready",
        generation=2,
    )
    service.get_instance.assert_called_once_with("app-a")


def test_mark_unavailable_is_generation_fenced() -> None:
    service = Mock()
    service.transition.return_value = False
    adapter = AgentRuntimeInstanceAdapter(service=service, provision=Mock(), rebuild=Mock())
    binding = InstanceBinding(
        app_id="app-a",
        tenant_id="tenant-a",
        node_id="node-a",
        status="ready",
        generation=7,
    )

    assert adapter.mark_unavailable(binding) is False
    service.transition.assert_called_once()
    assert service.transition.call_args.kwargs == {"generation": 7}


def test_lifecycle_dispatch_uses_canonical_app_id() -> None:
    provision = Mock()
    rebuild = Mock()
    adapter = AgentRuntimeInstanceAdapter(service=Mock(), provision=provision, rebuild=rebuild)

    adapter.request_provision(_identity())
    adapter.request_rebuild(_identity())

    provision.assert_called_once_with("app-a")
    rebuild.assert_called_once_with("app-a")

from __future__ import annotations

from dataclasses import dataclass

import pytest

from core.agent_sdk.application.session_runtime.contracts import (
    ConfigIdentity,
    InstanceBinding,
    ResolvedRuntimeIdentity,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
)
from core.agent_sdk.application.workspace.contracts import WorkspacePath, WriteFileCommand
from core.agent_sdk.application.workspace.facade import AgentWorkspaceFacade


@dataclass
class FakeResolver:
    identity: ResolvedRuntimeIdentity

    def resolve(self, request):
        self.request = request
        return self.identity


@dataclass
class FakeInstances:
    instance: InstanceBinding | None

    def __post_init__(self):
        self.provisioned = []

    def resolve(self, identity):
        self.identity = identity
        return self.instance

    def request_provision(self, identity):
        self.provisioned.append(identity)

    def request_rebuild(self, identity):
        raise AssertionError("Workspace operations must not rebuild the Runner")

    def mark_unavailable(self, instance):
        raise AssertionError("Workspace operations must not heal the Runner")


class FakeGateway:
    def __init__(self):
        self.calls = []

    def list_dir(self, key, path, *, instance_id, generation, cursor=None, limit=200):
        self.calls.append(("list", key, path, instance_id, generation, cursor, limit))
        return {"path": path, "entries": []}

    def read_file(self, key, path, *, instance_id, generation):
        self.calls.append(("read", key, path, instance_id, generation))
        return {"path": path, "text": "hello"}

    def read_file_raw(self, key, path, *, instance_id, generation, if_none_match=None):
        self.calls.append(("raw", key, path, instance_id, generation, if_none_match))
        return {"content": b"raw"}

    def write_file(self, key, command, *, instance_id, generation):
        self.calls.append(("write", key, command, instance_id, generation))
        return {"path": command.path.value}

    def upload_file(self, key, command, *, instance_id, generation):
        self.calls.append(("upload", key, command, instance_id, generation))
        return {"path": command.path.value}

    def delete_file(self, key, path, *, instance_id, generation):
        self.calls.append(("delete_file", key, path, instance_id, generation))
        return {"deleted": True}


class FakeGateways:
    def __init__(self, gateway):
        self.gateway = gateway
        self.nodes = []

    def for_node(self, node_id):
        self.nodes.append(node_id)
        return self.gateway


def _request() -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(tenant_id="tenant-1", actor_type="account", actor_id="account-1"),
        role=RuntimeRole.PREVIEW,
        requested_agent_id="agent-1",
    )


def _identity() -> ResolvedRuntimeIdentity:
    return ResolvedRuntimeIdentity(
        tenant_id="tenant-1",
        app_id="app-1",
        agent_id="agent-1",
        config_identity=ConfigIdentity(
            role=RuntimeRole.PREVIEW,
            source_kind="active_snapshot",
            source_id="snapshot-1",
            version="1",
            fingerprint="fp",
        ),
    )


def _instance(status: str = "ready", fault_code: str | None = None) -> InstanceBinding:
    return InstanceBinding(
        instance_id="instance-1",
        app_id="app-1",
        tenant_id="tenant-1",
        role=RuntimeRole.PREVIEW,
        node_id="node-a",
        status=status,
        generation=7,
        local_data_path="/data/app-1",
        fault_code=fault_code,
    )


def _facade(status: str = "ready", *, instance=True, fault_code: str | None = None):
    gateway = FakeGateway()
    instances = FakeInstances(_instance(status, fault_code) if instance else None)
    facade = AgentWorkspaceFacade(
        resolver=FakeResolver(_identity()),
        instances=instances,
        gateways=FakeGateways(gateway),
    )
    return facade, gateway, instances


def test_capabilities_authorizes_without_provisioning_runtime() -> None:
    facade, gateway, instances = _facade(instance=False)

    assert facade.capabilities(_request(), file_max_bytes=15 * 1024 * 1024) == {"file_max_bytes": 15 * 1024 * 1024}
    assert instances.provisioned == []
    assert gateway.calls == []


@pytest.mark.parametrize("status", ["ready", "running", "stopped", "maintenance"])
def test_list_is_available_without_running_container(status: str) -> None:
    facade, gateway, _ = _facade(status)

    result = facade.list_dir(_request(), WorkspacePath.root())

    assert result == {"path": "", "entries": []}
    assert gateway.calls[0][3:] == ("instance-1", 7, None, 200)


def test_raw_read_forwards_runtime_fence_and_revision() -> None:
    facade, gateway, _ = _facade("running")

    assert facade.read_file_raw(_request(), WorkspacePath.parse("asset.bin"), if_none_match='"rev-1"') == {
        "content": b"raw"
    }
    assert gateway.calls[0][0] == "raw"
    assert gateway.calls[0][3:] == ("instance-1", 7, '"rev-1"')


def test_write_forwards_runtime_fence() -> None:
    facade, gateway, _ = _facade("running")
    command = WriteFileCommand(path=WorkspacePath.parse("note.txt"), content=b"hello")

    assert facade.write_file(_request(), command) == {"path": "note.txt"}
    assert gateway.calls[0][0] == "write"
    assert gateway.calls[0][3:] == ("instance-1", 7)


def test_upload_forwards_runtime_fence_and_rejects_maintenance() -> None:
    facade, gateway, _ = _facade("running")
    command = WriteFileCommand(path=WorkspacePath.parse("assets/image.png"), content=b"png", create_only=True)

    assert facade.upload_file(_request(), command) == {"path": "assets/image.png"}
    assert gateway.calls[0][0] == "upload"
    assert gateway.calls[0][3:] == ("instance-1", 7)

    maintenance, _, _ = _facade("maintenance")
    with pytest.raises(InstanceMaintenance):
        maintenance.upload_file(_request(), command)


def test_maintenance_allows_delete_but_rejects_write() -> None:
    facade, gateway, _ = _facade("maintenance")

    assert facade.delete_file(_request(), WorkspacePath.parse("old.txt")) == {"deleted": True}
    with pytest.raises(InstanceMaintenance):
        facade.write_file(_request(), WriteFileCommand(path=WorkspacePath.parse("new.txt"), content=b"new"))
    assert [call[0] for call in gateway.calls] == ["delete_file"]


def test_missing_instance_requests_provision() -> None:
    facade, _, instances = _facade(instance=False)

    with pytest.raises(InstanceInitializing):
        facade.list_dir(_request(), WorkspacePath.root())

    assert instances.provisioned == [_identity()]


@pytest.mark.parametrize("status", ["unavailable", "deleting"])
def test_unavailable_instance_does_not_rebuild_runner(status: str) -> None:
    facade, _, instances = _facade(status)

    with pytest.raises(InstanceUnavailable):
        facade.list_dir(_request(), WorkspacePath.root())

    assert instances.provisioned == []


def test_unavailable_instance_with_fault_code_is_terminal() -> None:
    # A terminal fault (node permanently rejected a lifecycle request) must surface
    # as InstanceConfigFault, not a retryable InstanceUnavailable, so the workspace
    # UI shows a "needs repair" notice instead of a temporary-unavailable spinner.
    facade, _, instances = _facade("unavailable", fault_code="invalid_data_path")

    with pytest.raises(InstanceConfigFault):
        facade.list_dir(_request(), WorkspacePath.root())

    assert instances.provisioned == []


def test_initializing_instance_is_reported() -> None:
    facade, _, _ = _facade("initializing")

    with pytest.raises(InstanceInitializing):
        facade.list_dir(_request(), WorkspacePath.root())

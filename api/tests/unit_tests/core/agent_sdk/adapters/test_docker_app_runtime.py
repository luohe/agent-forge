"""Contract tests for DockerAppRuntime (Task 7, architecture §5 / Global Constraints).

Drives the adapter against a fake docker client so every container-spec guarantee
(mounts, security, resource caps, labels, loopback bind, env injection) is asserted
without a real Docker daemon. The fake records the spec the adapter built; no real
container is created.
"""

from __future__ import annotations

import asyncio

from core.agent_sdk.adapters.docker_app_runtime import DockerAppRuntime
from core.agent_sdk.application.app_runtime import AppRuntime
from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


class FakeContainer:
    def __init__(self, container_id: str, *, status: str = "running", health: str | None = "healthy") -> None:
        self.id = container_id
        self._status = status
        self._health = health
        self.started = False
        self.stopped = False
        self.removed = False
        # host port binding as docker-py exposes it via attrs
        self.attrs = {
            "State": {"Status": status, "Health": {"Status": health} if health else {}},
            "NetworkSettings": {"Ports": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "49xxx"}]}},
            "Mounts": [
                {"Destination": "/app-data/workspace", "Source": "/data/preview/app-1/workspace"},
                {"Destination": "/app-data/claude", "Source": "/data/preview/app-1/claude"},
            ],
        }

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: int | None = None) -> None:
        self.stopped = True

    def remove(self, force: bool = False) -> None:
        self.removed = True

    def reload(self) -> None:
        pass


class FakeContainersApi:
    def __init__(self) -> None:
        self.created_spec: dict | None = None
        self.created: dict[str, FakeContainer] = {}
        self.create_calls = 0
        self.listed: list[dict] = []

    def create(self, **kwargs) -> FakeContainer:
        self.create_calls += 1
        self.created_spec = kwargs
        container = FakeContainer(f"cid-{self.create_calls}")
        self.created[container.id] = container
        return container

    def get(self, container_id: str) -> FakeContainer:
        return self.created[container_id]

    def list(self, all=False, filters=None):
        return list(self.created.values())


class FakeDockerClient:
    def __init__(self) -> None:
        self.containers = FakeContainersApi()


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


def _runtime(**overrides) -> DockerAppRuntime:
    client = FakeDockerClient()
    rt = DockerAppRuntime(
        client=client,
        image="agentforge-app:latest",
        runner_token="tok-123",
        provider_env={"ANTHROPIC_BASE_URL": "https://x", "ANTHROPIC_AUTH_TOKEN": "secret"},
        **overrides,
    )
    return rt


# --- ensure_instance spec assertions (plan Step 1, verbatim semantics) -------


def test_ensure_instance_mounts_only_persisted_dirs(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        data_path = str(tmp_path / "app-1")
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", data_path, 3)
        assert isinstance(ref, RuntimeRef)
        assert ref.runtime_backend == "docker"

        spec = rt.client.containers.created_spec
        mounts = _normalized_mounts(spec)
        assert mounts == [
            (f"{data_path}/workspace", "/app-data/workspace", "rw"),
            (f"{data_path}/claude", "/app-data/claude", "rw"),
            (f"{data_path}/attachments", "/app-data/attachments", "ro"),
        ]

    asyncio.run(run())


def test_ensure_instance_security_and_resource_spec(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        spec = rt.client.containers.created_spec

        assert spec["read_only"] is False
        assert spec["cap_drop"] == ["ALL"]
        assert "no-new-privileges:true" in spec["security_opt"]
        assert spec["mem_limit"] == "2g"
        assert spec["nano_cpus"] == 1_000_000_000  # 1 CPU
        assert spec["pids_limit"] == 256
        assert spec["storage_opt"]["size"] is not None
        assert spec["name"] == "agentforge-app-1-preview"
        assert spec["labels"] == {
            "agentforge-app": "app-1",
            "agentforge-runtime-role": "preview",
            "agentforge-runtime-generation": "3",
            "agentforge-instance-id": "instance-1",
        }
        # docker.sock must never be mounted
        assert all("docker.sock" not in str(m) for m in _raw_mounts(spec))

    asyncio.run(run())


def test_ensure_instance_binds_loopback_and_injects_env(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        spec = rt.client.containers.created_spec

        # port 8080 bound to a 127.0.0.1 host port only
        binding = spec["ports"]["8080/tcp"]
        host_ip = binding[0] if isinstance(binding, tuple) else binding
        assert host_ip == "127.0.0.1"

        env = spec["environment"]
        assert env["MODE"] == "agent_runner"
        assert env["AGENT_RUNNER_TOKEN"] == "tok-123"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "secret"
        assert env["CLAUDE_CONFIG_DIR"] == "/app-data/claude"
        assert env["HOME"].startswith("/app-data/runtime")
        assert env["TMPDIR"].startswith("/app-data/runtime")
        assert env["XDG_CACHE_HOME"].startswith("/app-data/runtime")
        # The image venv bin must stay on PATH ahead of the system interpreter, or
        # `exec python` finds one without the app deps (agent_runner needs aiohttp).
        assert "/app/api/.venv/bin" in env["PATH"].split(":")

    asyncio.run(run())


def test_ensure_instance_injects_node_control_token_for_callbacks(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime(node_callback_url="http://node:8100", node_control_token="node-secret")
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)

        env = rt.client.containers.created_spec["environment"]
        assert env["AGENT_NODE_CALLBACK_URL"] == "http://node:8100"
        assert env["AGENT_NODE_CONTROL_TOKEN"] == "node-secret"
        assert env["AGENT_RUNNER_TOKEN"] == "tok-123"

    asyncio.run(run())


def test_ensure_instance_injects_runtime_env_over_provider_env(tmp_path) -> None:
    # Per-agent runtime env (resolved model/key/url/declared vars) must reach the
    # container and win over the node-level provider_env fallback — that is how a
    # tenant's own key replaces the shared node key (决策 3a).
    async def run() -> None:
        rt = _runtime()
        runtime_env = {"AGENT_RUNNER_MODEL": "claude-opus-4-5", "ANTHROPIC_AUTH_TOKEN": "per-agent", "FOO": "bar"}
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3, runtime_env=runtime_env)
        env = rt.client.containers.created_spec["environment"]
        assert env["AGENT_RUNNER_MODEL"] == "claude-opus-4-5"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "per-agent"  # overrides node-level "secret"
        assert env["FOO"] == "bar"
        # platform-owned container vars are still protected from override
        assert env["MODE"] == "agent_runner"
        assert env["AGENT_RUNNER_TOKEN"] == "tok-123"

    asyncio.run(run())


def test_ensure_instance_without_runtime_env_keeps_provider_env(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        env = rt.client.containers.created_spec["environment"]
        assert env["ANTHROPIC_AUTH_TOKEN"] == "secret"  # node-level fallback unchanged

    asyncio.run(run())


def test_ensure_instance_starts_the_container(tmp_path) -> None:
    # ensure promises a usable instance, so the Runner must be up — a created but
    # unstarted container would never bind its loopback port for callers to reach.
    async def run() -> None:
        rt = _runtime()
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        assert rt.client.containers.get(ref.runtime_id).started is True

    asyncio.run(run())


def test_ensure_instance_creates_bind_mount_source_dirs(tmp_path) -> None:
    # A bind mount fails if its host source dir does not exist; ensure must create
    # workspace, claude, and attachments before creating the container.
    async def run() -> None:
        rt = _runtime()
        data_path = str(tmp_path / "app-1")
        await rt.ensure_instance(_key(), "instance-1", "node-a", data_path, 3)
        assert (tmp_path / "app-1" / "workspace").is_dir()
        assert (tmp_path / "app-1" / "claude").is_dir()
        assert (tmp_path / "app-1" / "attachments").is_dir()

    asyncio.run(run())


def test_ensure_instance_runs_non_root_uid(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        spec = rt.client.containers.created_spec
        assert str(spec["user"]).startswith("1001")

    asyncio.run(run())


# --- lifecycle ---------------------------------------------------------------


def test_start_stop_destroy_delegate_to_container(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        container = rt.client.containers.get(ref.runtime_id)

        await rt.start(ref.runtime_id)
        assert container.started
        await rt.stop(ref.runtime_id)
        assert container.stopped
        await rt.destroy(ref.runtime_id)
        assert container.removed

    asyncio.run(run())


def test_inspect_reports_running_and_health_and_endpoint(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        status = await rt.inspect(ref.runtime_id)
        assert isinstance(status, RuntimeStatus)
        assert status.running is True
        assert status.healthy is True
        assert status.endpoint is not None
        assert status.endpoint.startswith("127.0.0.1:")

    asyncio.run(run())


def test_docker_runtime_satisfies_app_runtime_protocol() -> None:
    assert isinstance(_runtime(), AppRuntime)


# --- DockerContainerIndex / DockerContainerCleaner (Task 9 composition) -------


class _LabelledContainer:
    def __init__(self, cid: str, app_id: str, role: str = "preview", generation: int = 3) -> None:
        self.id = cid
        self.labels = {
            "agentforge-app": app_id,
            "agentforge-runtime-role": role,
            "agentforge-runtime-generation": str(generation),
            "agentforge-instance-id": "instance-1",
        }
        self.removed = False
        self.attrs = {
            "Mounts": [
                {"Destination": "/app-data/workspace", "Source": "/data/preview/app-1/workspace"},
                {"Destination": "/app-data/claude", "Source": "/data/preview/app-1/claude"},
            ]
        }

    def reload(self) -> None:
        pass

    def remove(self, force: bool = False) -> None:
        self.removed = True


class _ListableContainers:
    def __init__(self, containers: list[_LabelledContainer]) -> None:
        self._containers = containers
        self.list_filters: list[dict] = []

    def list(self, all=False, filters=None):
        import builtins

        self.list_filters.append(filters or {})
        labels = (filters or {}).get("label", [])
        if isinstance(labels, str):
            labels = [labels]
        if labels:
            expected = dict(label.split("=", 1) for label in labels if "=" in label)
            return [c for c in self._containers if builtins.all(c.labels.get(k) == v for k, v in expected.items())]
        return list(self._containers)


class _ClientWithContainers:
    def __init__(self, containers: list[_LabelledContainer]) -> None:
        self.containers = _ListableContainers(containers)


def test_container_index_finds_by_app_label() -> None:
    async def run() -> None:
        from core.agent_sdk.adapters.docker_app_runtime import DockerContainerIndex

        client = _ClientWithContainers([_LabelledContainer("cid-1", "app-1")])
        index = DockerContainerIndex(client)
        assert (await index.find(_key())).runtime_id == "cid-1"
        assert await index.find(RuntimeInstanceKey(app_id="app-2", role=RuntimeRole.PREVIEW)) is None

    asyncio.run(run())


def test_container_index_filters_role_and_generation() -> None:
    async def run() -> None:
        from core.agent_sdk.adapters.docker_app_runtime import DockerContainerIndex

        containers = [
            _LabelledContainer("cid-preview", "app-1", "preview", 3),
            _LabelledContainer("cid-published", "app-1", "published", 4),
        ]
        index = DockerContainerIndex(_ClientWithContainers(containers))

        assert (await index.find(_key(), "instance-1", generation=3)).runtime_id == "cid-preview"
        assert (await index.find(_key(RuntimeRole.PUBLISHED), "instance-1", generation=4)).runtime_id == "cid-published"
        assert await index.find(_key(), "instance-1", generation=4) is None

    asyncio.run(run())


def test_container_cleaner_removes_all_labelled() -> None:
    async def run() -> None:
        from core.agent_sdk.adapters.docker_app_runtime import DockerContainerCleaner

        containers = [_LabelledContainer("cid-1", "old-a"), _LabelledContainer("cid-2", "old-b")]
        client = _ClientWithContainers(containers)
        cleaner = DockerContainerCleaner(client)
        removed = await cleaner.remove_labelled()
        assert set(removed) == {"old-a", "old-b"}
        assert all(c.removed for c in containers)

    asyncio.run(run())


# --- helpers -----------------------------------------------------------------


def _raw_mounts(spec: dict) -> list:
    return spec.get("mounts") or spec.get("volumes") or []


def _normalized_mounts(spec: dict) -> list[tuple[str, str, str]]:
    """Normalize whatever mount representation the adapter used to (src, dst, mode)."""
    out: list[tuple[str, str, str]] = []
    for mount in _raw_mounts(spec):
        # adapter uses docker.types.Mount-like dicts or Mount objects
        source = getattr(mount, "source", None) or (mount.get("Source") if isinstance(mount, dict) else None)
        target = getattr(mount, "target", None) or (mount.get("Target") if isinstance(mount, dict) else None)
        read_only = getattr(mount, "read_only", None)
        if read_only is None and isinstance(mount, dict):
            read_only = mount.get("ReadOnly", False)
        out.append((source, target, "ro" if read_only else "rw"))
    return out

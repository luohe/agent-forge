"""Contract tests for DockerAppRuntime (Task 7, architecture §5 / Global Constraints).

Drives the adapter against a fake docker client so every container-spec guarantee
(mounts, security, resource caps, labels, loopback bind, env injection) is asserted
without a real Docker daemon. The fake records the spec the adapter built; no real
container is created.
"""

from __future__ import annotations

import asyncio

import pytest

from core.agent_sdk.adapters.docker_app_runtime import (
    DockerAppRuntime,
    RunnerTokenStore,
    container_view_node_url,
    detect_container_network,
    ensure_internal_network,
)
from core.agent_sdk.application.app_runtime import AppRuntime
from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole as GatewayRuntimeRole
from core.agent_sdk.node.model_proxy.contracts import RuntimePhysicalIdentity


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
            "NetworkSettings": {
                "Ports": {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "49xxx"}]},
                "Networks": {},
            },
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
        container.labels = kwargs.get("labels", {})
        self.created[container.id] = container
        return container

    def get(self, container_id: str) -> FakeContainer:
        return self.created[container_id]

    def list(self, all=False, filters=None):
        return list(self.created.values())


class FakeNetwork:
    def __init__(self, name: str, *, internal: bool = False) -> None:
        self.name = name
        self.attrs = {"Internal": internal}
        self.connected: list[FakeContainer] = []

    def reload(self) -> None:
        pass

    def connect(self, container: FakeContainer) -> None:
        self.connected.append(container)
        container.attrs["NetworkSettings"]["Networks"][self.name] = {
            "IPAddress": "172.28.0.3",
            "EndpointID": "endpoint",
        }


class FakeNetworksApi:
    def __init__(self) -> None:
        self.items: dict[str, FakeNetwork] = {}

    def get(self, name: str) -> FakeNetwork:
        return self.items.setdefault(name, FakeNetwork(name))


class FakeDockerClient:
    """默认伪装 overlay2+xfs(支持 storage-opt);driver/backing 可覆盖。"""

    def __init__(self, *, driver: str = "overlay2", backing_fs: str = "xfs") -> None:
        self.containers = FakeContainersApi()
        self.networks = FakeNetworksApi()
        self._driver = driver
        self._backing_fs = backing_fs

    def info(self) -> dict:
        return {"Driver": self._driver, "DriverStatus": [["Backing Filesystem", self._backing_fs]]}


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


def _runtime(**overrides) -> DockerAppRuntime:
    client = FakeDockerClient()
    settings = {
        "model_proxy_network": "agent-model",
        "model_proxy_url": "http://172.22.0.1:8110",
        "model_proxy_default_model": "agentforge-model",
    }
    settings.update(overrides)
    rt = DockerAppRuntime(client=client, image="agentforge-app:latest", runner_token="tok-123", **settings)
    return rt


class _SelfConfigStub:
    """Duck-typed NodeSelfConfig stand-in (logical-binding infra TRD §2 seam).

    The runtime adapters never import the holder type; agent_node.py injects
    lambdas over it, so the contract under test is ``effective_node_id`` /
    ``platform_config`` attribute reads at use time.
    """

    def __init__(self, physical_node_id: str = "phys-1") -> None:
        self.physical_node_id = physical_node_id
        self.internal_url = "http://phys:8100"
        self.bound = False
        self.logical_node_id: str | None = None
        self.service_state: str | None = None
        self.platform_config: dict | None = None

    @property
    def effective_node_id(self) -> str:
        return self.logical_node_id if self.bound and self.logical_node_id else self.physical_node_id

    def bind(self, logical_node_id: str, platform_config: dict | None = None) -> None:
        self.bound = True
        self.logical_node_id = logical_node_id
        self.service_state = "serving"
        self.platform_config = platform_config


def test_destroy_stamps_identity_with_current_effective_node_id(tmp_path) -> None:
    # 绑定切换后 destroy 的 identity_forget 必须用当前 effective id（逻辑 id），
    # 否则模型代理缓存残留旧物理 id（infra TRD §4 有效身份贯穿）。
    async def run() -> None:
        holder = _SelfConfigStub()
        forgotten = []
        rt = _runtime(node_id=lambda: holder.effective_node_id, identity_forget=forgotten.append)
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        holder.bind("logical-a")
        await rt.destroy(ref.runtime_id)
        assert [identity.node_id for identity in forgotten] == ["logical-a"]

    asyncio.run(run())


def test_container_cleaner_stamps_identity_with_current_effective_node_id() -> None:
    async def run() -> None:
        from core.agent_sdk.adapters.docker_app_runtime import DockerContainerCleaner

        holder = _SelfConfigStub()
        holder.bind("logical-a")
        forgotten = []
        containers = [_LabelledContainer("cid-1", "app-1")]
        cleaner = DockerContainerCleaner(
            _ClientWithContainers(containers),
            identity_forget=forgotten.append,
            node_id=lambda: holder.effective_node_id,
        )
        await cleaner.remove_labelled()
        assert [identity.node_id for identity in forgotten] == ["logical-a"]

    asyncio.run(run())


def test_container_spec_reads_layer_size_and_logical_model_from_platform_config(tmp_path) -> None:
    # 平台级 ② 项（可写层上限 / 逻辑模型名）从持有器 platform_config 请求时读：
    # config-pull 刷新后新容器直接用新值（AC-3，infra TRD §5）。
    async def run() -> None:
        holder = _SelfConfigStub()
        holder.bind(
            "logical-a",
            {"app_default_layer_size": "4G", "model_proxy_logical_model": "logical-model-v2"},
        )
        rt = _runtime(
            model_proxy_default_model="env-fallback-model",
            platform_config_provider=lambda: holder.platform_config,
        )
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        spec = rt.client.containers.created_spec
        assert spec["storage_opt"]["size"] == "4G"
        assert spec["environment"]["ANTHROPIC_MODEL"] == "logical-model-v2"

        holder.platform_config = {
            "app_default_layer_size": "8G",
            "model_proxy_logical_model": "logical-model-v3",
        }
        await rt.ensure_instance(_key(), "instance-2", "node-a", str(tmp_path / "app-2"), 2)
        spec = rt.client.containers.created_spec
        assert spec["storage_opt"]["size"] == "8G"
        assert spec["environment"]["ANTHROPIC_MODEL"] == "logical-model-v3"

    asyncio.run(run())


def test_container_spec_falls_back_to_env_defaults_without_platform_config(tmp_path) -> None:
    async def run() -> None:
        holder = _SelfConfigStub()  # unbound: platform_config is None
        rt = _runtime(
            model_proxy_default_model="env-model",
            default_layer_size="3G",
            platform_config_provider=lambda: holder.platform_config,
        )
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        spec = rt.client.containers.created_spec
        assert spec["storage_opt"]["size"] == "3G"
        assert spec["environment"]["ANTHROPIC_MODEL"] == "env-model"

    asyncio.run(run())


def test_platform_config_empty_layer_size_is_explicit_off(tmp_path) -> None:
    async def run() -> None:
        holder = _SelfConfigStub()
        holder.bind("logical-a", {"app_default_layer_size": ""})
        rt = _runtime(default_layer_size="3G", platform_config_provider=lambda: holder.platform_config)
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        assert "storage_opt" not in rt.client.containers.created_spec

    asyncio.run(run())


def test_runner_tokens_are_scoped_to_role_instance_and_generation_and_revocable() -> None:
    store = RunnerTokenStore()
    preview = _key(RuntimeRole.PREVIEW)
    published = _key(RuntimeRole.PUBLISHED)

    preview_one = store.issue(preview, "instance-1", 1)
    preview_two = store.issue(preview, "instance-2", 1)
    published_one = store.issue(published, "instance-1", 1)
    next_generation = store.issue(preview, "instance-1", 2)

    assert len({preview_one, preview_two, published_one, next_generation}) == 4
    assert store.get(preview, "instance-2", 1) == preview_two
    assert store.get(published, "instance-1", 1) == published_one
    assert store.get(preview, "instance-1", 2) == next_generation
    with pytest.raises(RuntimeError):
        store.get(preview, "instance-1", 1)

    store.revoke(RuntimePhysicalIdentity("node-a", "app-1", GatewayRuntimeRole.PREVIEW, "instance-1", 2))
    with pytest.raises(RuntimeError):
        store.get(preview, "instance-1", 2)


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


class _StorageOptRejectingContainers(FakeContainersApi):
    """不支持 storage-opt 的 dockerd:create 带 storage_opt 即以任意文案 500。"""

    _ERROR = "500 Server Error: filesystem does not support, or has not enabled quotas"

    def __init__(self) -> None:
        super().__init__()
        self.specs: list[dict] = []

    def create(self, **kwargs) -> FakeContainer:
        self.specs.append(kwargs)
        if "storage_opt" in kwargs:
            raise Exception(self._ERROR)
        return super().create(**kwargs)


def test_ensure_instance_degrades_storage_opt_when_driver_rejects(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        rejecting = _StorageOptRejectingContainers()
        rt.client.containers = rejecting

        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        # 首次带 storage_opt 被拒 → 同一 ensure 内摘除重试成功(不依赖报错文案)
        assert ref.runtime_id is not None
        assert len(rejecting.specs) == 2
        assert "storage_opt" in rejecting.specs[0]
        assert "storage_opt" not in rejecting.specs[1]
        assert rt._storage_opt_usable is False

        # 进程内降级是持久的:下一次 ensure 直接不携带,不再先炸一次
        await rt.ensure_instance(_key(), "instance-2", "node-a", str(tmp_path / "app-2"), 2)
        assert len(rejecting.specs) == 3
        assert "storage_opt" not in rejecting.specs[2]

    asyncio.run(run())


def test_ensure_instance_skips_storage_opt_when_probe_sees_vfs(tmp_path) -> None:
    """vfs driver 由 docker info 探测直接排除,连一次失败 create 都不付出。"""

    async def run() -> None:
        client = FakeDockerClient(driver="vfs")
        rt = DockerAppRuntime(
            client=client,
            image="agentforge-app:latest",
            model_proxy_network="agent-model",
            model_proxy_url="http://172.22.0.1:8110",
            model_proxy_default_model="agentforge-model",
        )
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        assert ref.runtime_id is not None
        assert client.containers.create_calls == 1  # 无重试
        assert "storage_opt" not in client.containers.created_spec
        assert rt._storage_opt_usable is False

    asyncio.run(run())


def test_ensure_instance_skips_storage_opt_when_overlay_backing_is_overlayfs(tmp_path) -> None:
    """overlay2 on overlayfs(DinD 常态)同为确定不支持组合。"""

    async def run() -> None:
        client = FakeDockerClient(driver="overlay2", backing_fs="overlayfs")
        rt = DockerAppRuntime(
            client=client,
            image="agentforge-app:latest",
            model_proxy_network="agent-model",
            model_proxy_url="http://172.22.0.1:8110",
            model_proxy_default_model="agentforge-model",
        )
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        assert client.containers.create_calls == 1
        assert "storage_opt" not in client.containers.created_spec

    asyncio.run(run())


def test_ensure_instance_attempts_storage_opt_when_info_unavailable(tmp_path) -> None:
    """info() 抛错(daemon 未就绪等)时不预判,按支持处理、盲重试兜底。"""

    async def run() -> None:
        rt = _runtime()
        rejecting = _StorageOptRejectingContainers()
        rt.client.containers = rejecting

        def _boom() -> dict:
            raise Exception("daemon not ready")

        rt.client.info = _boom  # type: ignore[method-assign]
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        assert ref.runtime_id is not None
        assert len(rejecting.specs) == 2  # 带 → 拒 → 摘除重试成功
        assert rt._storage_opt_usable is False

    asyncio.run(run())


def test_create_failure_unrelated_to_storage_opt_does_not_degrade(tmp_path) -> None:
    """带/不带 storage_opt 都失败(镜像缺失等):不降级,错误原样上抛。"""

    async def run() -> None:
        rt = _runtime()

        class _AlwaysFail(FakeContainersApi):
            def create(self, **kwargs) -> FakeContainer:
                raise Exception("No such image: agentforge-app:latest")

        rt.client.containers = _AlwaysFail()
        try:
            await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
            raise AssertionError("expected create to fail")
        except Exception as error:
            assert "No such image" in str(error)
        assert rt._storage_opt_usable is True  # 未降级

    asyncio.run(run())


def test_ensure_instance_honors_empty_layer_size_as_explicit_off(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime(default_layer_size="")
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 1)
        assert "storage_opt" not in rt.client.containers.created_spec

    asyncio.run(run())


def test_ensure_instance_keeps_default_egress_and_connects_proxy_network(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime(
            model_proxy_network="agent-model",
            model_proxy_url="http://model-proxy:8110",
            model_proxy_default_model="logical-claude",
        )
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        spec = rt.client.containers.created_spec
        assert "network" not in spec
        container = next(iter(rt.client.containers.created.values()))
        assert rt.client.networks.get("agent-model").connected == [container]
        env = spec["environment"]
        assert env["ANTHROPIC_BASE_URL"] == "http://model-proxy:8110"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "agentforge-node-proxy"
        assert env["ANTHROPIC_MODEL"] == "logical-claude"
        assert "access-token" not in repr(env)

    asyncio.run(run())


def test_inspect_prefers_container_network_endpoint_for_containerized_node(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime(runner_network="dify_default")
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        container = rt.client.containers.get(ref.runtime_id)
        container.attrs["NetworkSettings"]["Networks"]["dify_default"] = {"IPAddress": "172.30.0.9"}

        status = await rt.inspect(ref.runtime_id)

        assert rt.client.containers.created_spec["network"] == "dify_default"
        assert status.endpoint == "172.30.0.9:8080"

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
        assert env["AGENT_RUNNER_TOKEN"]
        assert env["AGENT_RUNNER_TOKEN"] != "tok-123"
        assert env["ANTHROPIC_AUTH_TOKEN"] == "agentforge-node-proxy"
        assert env["CLAUDE_CONFIG_DIR"] == "/app-data/claude"
        assert env["HOME"].startswith("/app-data/runtime")
        assert env["TMPDIR"].startswith("/app-data/runtime")
        assert env["XDG_CACHE_HOME"].startswith("/app-data/runtime")
        # The image venv bin must stay on PATH ahead of the system interpreter, or
        # `exec python` finds one without the app deps (agent_runner needs aiohttp).
        assert "/app/api/.venv/bin" in env["PATH"].split(":")

    asyncio.run(run())


def test_ensure_instance_injects_callback_url_not_control_token(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime(node_callback_url="http://node:8100")
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)

        env = rt.client.containers.created_spec["environment"]
        # The deployment-level control token must never enter the container.
        assert "AGENT_NODE_CONTROL_TOKEN" not in env
        # The Node callback URL is injected so the container can reach the outbound
        # internal endpoints (tool-call/completions); it forwards the same
        # AGENT_RUNNER_TOKEN (A1/B2) rather than the control token.
        assert env["AGENT_NODE_CALLBACK_URL"] == "http://node:8100"
        assert env["AGENT_RUNNER_TOKEN"]
        assert env["AGENT_RUNNER_TOKEN"] != "tok-123"

    asyncio.run(run())


def test_container_view_node_url_passes_through_when_node_is_containerized() -> None:
    # A dedicated node that is itself a container sits on the shared runner bridge;
    # its control-plane URL already names an address the App container can reach.
    assert container_view_node_url("http://10.0.0.12:8100", runner_network="runner") == "http://10.0.0.12:8100"
    assert container_view_node_url("http://127.0.0.1:8100", runner_network="runner") == "http://127.0.0.1:8100"


def test_container_view_node_url_rewrites_loopback_for_host_node() -> None:
    # dev-hybrid: the Node runs as a host process (no runner_network). A loopback
    # control-plane URL must become the host gateway so the container reaches the
    # Node instead of itself.
    assert container_view_node_url("http://127.0.0.1:8100", runner_network=None) == "http://host.docker.internal:8100"
    assert container_view_node_url("http://localhost:8100", runner_network=None) == "http://host.docker.internal:8100"


def test_container_view_node_url_keeps_non_loopback_host_for_host_node() -> None:
    # A host Node reached over a real LAN address already works from the container.
    assert container_view_node_url("http://10.0.0.12:8100", runner_network=None) == "http://10.0.0.12:8100"


def test_ensure_instance_rewrites_loopback_callback_url_for_host_node(tmp_path) -> None:
    async def run() -> None:
        # runner_network omitted → host-process Node; loopback callback must translate.
        rt = _runtime(node_callback_url="http://127.0.0.1:8100")
        await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        env = rt.client.containers.created_spec["environment"]
        assert env["AGENT_NODE_CALLBACK_URL"] == "http://host.docker.internal:8100"

    asyncio.run(run())


def test_ensure_instance_rejects_provider_secrets_in_runtime_env(tmp_path) -> None:
    async def run() -> None:
        rt = _runtime()
        try:
            await rt.ensure_instance(
                _key(),
                "instance-1",
                "node-a",
                str(tmp_path / "app-1"),
                3,
                runtime_env={"ANTHROPIC_API_KEY": "must-not-leak"},
            )
        except ValueError:
            pass
        else:
            raise AssertionError("provider secret must not enter the container")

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


def test_destroy_forgets_complete_runtime_identity(tmp_path) -> None:
    async def run() -> None:
        forgotten = []
        rt = _runtime(node_id="node-a", identity_forget=forgotten.append)
        ref = await rt.ensure_instance(_key(), "instance-1", "node-a", str(tmp_path / "app-1"), 3)
        await rt.destroy(ref.runtime_id)
        assert forgotten == [
            RuntimePhysicalIdentity(
                node_id="node-a",
                app_id="app-1",
                runtime_role=GatewayRuntimeRole.PREVIEW,
                instance_id="instance-1",
                generation=3,
            )
        ]

    asyncio.run(run())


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


def test_detect_container_network_excludes_proxy_network(monkeypatch) -> None:
    container = FakeContainer("agent-node")
    container.attrs["NetworkSettings"]["Networks"] = {
        "agent-model": {"IPAddress": "172.28.0.2"},
        "dify_default": {"IPAddress": "172.30.0.2"},
    }
    client = FakeDockerClient()
    client.containers.created["agent-node"] = container
    client.networks.items["agent-model"] = FakeNetwork("agent-model", internal=True)
    client.networks.items["dify_default"] = FakeNetwork("dify_default")
    monkeypatch.setattr("socket.gethostname", lambda: "agent-node")

    assert detect_container_network(client, excluded_network="agent-model") == "dify_default"


def test_internal_network_returns_bridge_gateway() -> None:
    class Network:
        attrs = {
            "Internal": True,
            "Driver": "bridge",
            "IPAM": {"Config": [{"Gateway": "172.28.0.1", "Subnet": "172.28.0.0/16"}]},
        }

        def reload(self) -> None:
            pass

    class Networks:
        def get(self, _name):
            return Network()

    client = type("Client", (), {"networks": Networks()})()
    assert ensure_internal_network(client, "agent-model") == "172.28.0.1"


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

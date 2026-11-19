"""DockerAppRuntime — the sole ``docker`` integration point (Task 7, §5).

Implements the Task 2 :class:`AppRuntime` port against a Docker daemon: one
container per App, its persistent directories bind-mounted, hardened per the
Global Constraints, and its Runner (:8080) bound to a random ``127.0.0.1`` host
port. This adapter is the *only* module permitted to ``import docker`` — the
business layers depend on the ``AppRuntime`` Protocol, never on docker-py.

Container spec (Global Constraints, hardening):

- mounts: ``{data_path}/workspace`` → ``/app-data/workspace`` and
  ``{data_path}/claude`` → ``/app-data/claude`` are ``rw``;
  ``{data_path}/attachments`` → ``/app-data/attachments`` is ``ro``. ``runtime/``
  and pip/npm caches live on the default writable layer (rebuilt each start).
- security: non-root fixed UID 1001, ``cap_drop=["ALL"]``,
  ``security_opt=["no-new-privileges:true"]``, non-read-only rootfs, no
  ``docker.sock`` mount.
- resources: 2 GB memory, 1 CPU, 256 PIDs, default-layer ``storage_opt.size``
  write ceiling.
- network: keep the default egress bridge, additionally join the proxy-only bridge,
  and publish 8080 to a random ``127.0.0.1`` host port for host-mode Nodes.
- env: per-container Bearer token, Provider credentials (injected at runtime,
  never persisted), and the cwd / CLAUDE_CONFIG_DIR / HOME / TMPDIR /
  XDG_CACHE_HOME / PATH / pip / npm targets that keep Bash-installed deps runnable.
- labels: ``agentforge-app={app_id}`` for discovery and startup cleanup.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from secrets import token_urlsafe
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node.container_manager import IndexedContainer
from core.agent_sdk.node.model_proxy.contracts import RuntimePhysicalIdentity

# Container-internal fixed paths (Task 0 freeze / G-11 / G-9).
_WORKSPACE_MOUNT = "/app-data/workspace"
_CLAUDE_MOUNT = "/app-data/claude"
_ATTACHMENTS_MOUNT = "/app-data/attachments"
_RUNTIME_DIR = "/app-data/runtime"
_CONTAINER_UID = 1001
_LOGGER = logging.getLogger(__name__)
_RUNNER_PORT = "8080/tcp"
_APP_LABEL = "agentforge-app"
_ROLE_LABEL = "agentforge-runtime-role"
_GENERATION_LABEL = "agentforge-runtime-generation"
_INSTANCE_LABEL = "agentforge-instance-id"

# The image installs Python deps into this venv (Dockerfile VIRTUAL_ENV) and puts
# its bin first on PATH; ``agent_runner`` imports aiohttp from there. Our PATH
# override must keep it ahead of the system interpreter, or ``exec python`` finds
# /usr/local/bin/python (no app deps) and the Runner dies with ModuleNotFoundError.
_VENV_BIN = "/app/api/.venv/bin"

# Resource caps (Global Constraints): 2GB / 1CPU / 256 PID.
_MEM_LIMIT = "2g"
_NANO_CPUS = 1_000_000_000
_PIDS_LIMIT = 256
_DEFAULT_LAYER_SIZE = "2G"  # default writable layer write ceiling (storage-opt)

_RUNTIME_BACKEND = "docker"

# Control-plane Node URLs may be written against the host's own loopback in
# dev-hybrid (Node runs as a host process); inside an App container those hosts
# mean the container itself, so they must translate to the Docker Desktop host
# gateway before the callback URL reaches the container.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})
_HOST_GATEWAY = "host.docker.internal"


class RunnerTokenStore:
    """Node-memory-only credentials scoped to one physical runtime generation."""

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, str, int], str] = {}

    def issue(self, key: RuntimeInstanceKey, instance_id: str, generation: int) -> str:
        identity_prefix = (key.role.value, instance_id)
        self._tokens = {
            token_key: value for token_key, value in self._tokens.items() if token_key[:2] != identity_prefix
        }
        token = token_urlsafe(48)
        self._tokens[(*identity_prefix, generation)] = token
        return token

    def get(self, key: RuntimeInstanceKey, instance_id: str, generation: int) -> str:
        try:
            return self._tokens[(key.role.value, instance_id, generation)]
        except KeyError as error:
            raise RuntimeError("Runner credential is unavailable for runtime generation") from error

    def revoke(self, identity: RuntimePhysicalIdentity) -> None:
        self._tokens.pop((identity.runtime_role.value, identity.instance_id, identity.generation), None)


class DockerAppRuntime:
    """Docker-backed :class:`AppRuntime`: one hardened container per App."""

    def __init__(
        self,
        *,
        client: Any,
        image: str,
        model_proxy_network: str,
        model_proxy_url: str,
        model_proxy_default_model: str,
        runner_token: str | None = None,
        default_layer_size: str = _DEFAULT_LAYER_SIZE,
        node_callback_url: str | None = None,
        runner_network: str | None = None,
        model_proxy_placeholder_auth: str = "agentforge-node-proxy",
        node_id: str | Callable[[], str | None] | None = None,
        identity_forget: Any | None = None,
        runner_tokens: RunnerTokenStore | None = None,
        platform_config_provider: Callable[[], Mapping[str, Any] | None] | None = None,
    ) -> None:
        self.client = client
        self._image = image
        self._legacy_runner_token = runner_token
        self._runner_tokens = runner_tokens or RunnerTokenStore()
        self._default_layer_size = default_layer_size
        # node_id / platform_config 支持「使用时读」注入（agent-node-logical-binding
        # infra TRD §4/§5）：callable 取自持有器 effective_node_id / platform_config，
        # 绑定切换与 config-pull 刷新无需重建 runtime 即生效。静态 str / None 行为不变。
        self._platform_config_provider = platform_config_provider
        # storage-opt size 是否可用:None = 未探测。首次组 spec 时按 docker info
        # 判定(Driver/Backing Filesystem,vfs 与 overlay 底直接排除),create 盲重试
        # 兜底剩余组合(overlay2+xfs 未挂 pquota 等 info 看不出的场景)。
        self._storage_opt_usable: bool | None = None
        if not model_proxy_network or not model_proxy_url or not model_proxy_default_model:
            raise ValueError("model proxy network, url, and logical model are required")
        self._node_callback_url = node_callback_url
        self._model_proxy_network = model_proxy_network
        self._runner_network = runner_network
        self._model_proxy_url = model_proxy_url
        self._model_proxy_placeholder_auth = model_proxy_placeholder_auth
        self._model_proxy_default_model = model_proxy_default_model
        self._node_id = node_id
        self._identity_forget = identity_forget

    def _current_node_id(self) -> str | None:
        node_id = self._node_id
        return node_id() if callable(node_id) else node_id

    def _platform_value(self, key: str) -> Any:
        """Read one platform-level config value; ``None`` = fall back to env defaults."""
        if self._platform_config_provider is None:
            return None
        config = self._platform_config_provider()
        if not config:
            return None
        return config.get(key)

    def _current_layer_size(self) -> str:
        layer_size = self._platform_value("app_default_layer_size")
        # 显式空串保留「显式关闭 storage-opt」语义；只有缺值才回退 env 默认。
        return self._default_layer_size if layer_size is None else layer_size

    def _current_logical_model(self) -> str:
        return self._platform_value("model_proxy_logical_model") or self._model_proxy_default_model

    async def ensure_instance(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> RuntimeRef:
        """Create and start the App's hardened container, returning its ref.

        ``ensure`` promises a usable instance, so the container is started here —
        its Runner (:8080) is up by the time callers inspect for the loopback
        endpoint. Creation carries the label, so a concurrent/duplicate ensure is
        de-duplicated one layer up by the container manager's label re-check.

        ``runtime_env`` is the per-agent env increment (resolved model / tenant
        credentials / declared vars); it is layered over the node-level
        ``provider_env`` fallback but can never overwrite the platform-owned
        container control vars (see :meth:`_environment`).
        """
        self._ensure_mount_sources(data_path)
        runner_token = self._runner_tokens.issue(key, instance_id, generation)
        container = self._create_container(
            self._container_spec(key, instance_id, data_path, generation, runtime_env or {}, runner_token)
        )
        self.client.networks.get(self._model_proxy_network).connect(container)
        container.start()
        return RuntimeRef(runtime_backend=_RUNTIME_BACKEND, runtime_id=container.id)

    async def start(self, runtime_id: str) -> None:
        self.client.containers.get(runtime_id).start()

    async def stop(self, runtime_id: str) -> None:
        # 快速停: 直接 SIGKILL, 不等 docker stop 的 10s grace —— 下线/维护目标是让节点立刻冷下来,
        # 本机停容器已经是冷停, 不需要 docker stop 那几次额外优雅多空格。
        self.client.containers.get(runtime_id).kill()

    async def destroy(self, runtime_id: str) -> None:
        container = self.client.containers.get(runtime_id)
        identity = _container_identity(container, self._current_node_id())
        container.remove(force=True)
        if identity is not None:
            self._runner_tokens.revoke(identity)
            if self._identity_forget is not None:
                self._identity_forget(identity)

    async def inspect(self, runtime_id: str) -> RuntimeStatus:
        container = self.client.containers.get(runtime_id)
        container.reload()
        attrs = getattr(container, "attrs", {}) or {}
        state = attrs.get("State", {})
        running = state.get("Status") == "running"
        healthy = _health_bit(state)
        endpoint = _network_endpoint(attrs, self._runner_network) or _loopback_endpoint(attrs)
        return RuntimeStatus(runtime_id=runtime_id, running=running, healthy=healthy, endpoint=endpoint)

    # -- spec -----------------------------------------------------------------

    def _ensure_mount_sources(self, data_path: str) -> None:
        """Create the bind-mount source dirs before ``create`` (docker requires them).

        A bind mount fails if its host source path does not exist, so the three
        persistent App dirs must exist before container creation. This is a
        docker-bind concern (other backends have no such rule), so it lives here.
        The dirs are chowned to the container UID (G-9) so the non-root Runner can
        access them; chown is best-effort — an unprivileged Node Agent host (e.g.
        local dev) cannot chown to another uid, and there the ambient owner already
        matches, so a failure is tolerated.
        """
        import os

        base = data_path.rstrip("/")
        for sub in ("workspace", "claude", "attachments"):
            path = f"{base}/{sub}"
            os.makedirs(path, exist_ok=True)
            try:
                os.chown(path, _CONTAINER_UID, _CONTAINER_UID)
            except (PermissionError, OSError):
                pass

    def _container_spec(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, str],
        runner_token: str,
    ) -> dict[str, Any]:
        spec: dict[str, Any] = {
            "image": self._image,
            "name": f"agentforge-{key.app_id}-{key.role.value}",
            # 行云构建平台会往镜像里注入自己的 ENTRYPOINT(实测为
            # `chmod +x /home/admin/clean_export.sh && sh … && <原 entrypoint>`,
            # JDOS 报警小助手系惯例;clean_export.sh 不存在时 && 链短路,容器秒退)。
            # 旧 docker import 链的镜像 config 由我们自写、无此注入;pull 化后必须
            # 在 create 时显式覆盖回业务入口(2026-11-11 行云实踩,runner 循环秒死)。
            "entrypoint": ["/bin/bash", "/app/api/docker/entrypoint.sh"],
            "detach": True,
            "user": f"{_CONTAINER_UID}:{_CONTAINER_UID}",
            "read_only": False,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "mem_limit": _MEM_LIMIT,
            "nano_cpus": _NANO_CPUS,
            "pids_limit": _PIDS_LIMIT,
            "mounts": self._mounts(data_path),
            "ports": {_RUNNER_PORT: ("127.0.0.1", None)},  # random loopback host port
            "environment": self._environment(key, instance_id, generation, runtime_env, runner_token),
            "labels": {
                _APP_LABEL: key.app_id,
                _ROLE_LABEL: key.role.value,
                _GENERATION_LABEL: str(generation),
                _INSTANCE_LABEL: instance_id,
            },
            "log_config": {"type": "json-file", "config": {"max-size": "10m", "max-file": "3"}},
        }
        if self._runner_network:
            spec["network"] = self._runner_network
        # storage_opt.size 只有部分 driver 支持;空值 = 显式关闭;探测到不支持的
        # driver(vfs / overlay 底)后进程内不再携带
        layer_size = self._current_layer_size()
        if layer_size and self._storage_opt_supported():
            spec["storage_opt"] = {"size": layer_size}
        return spec

    # -- capability probe -----------------------------------------------------

    def _storage_opt_supported(self) -> bool:
        """storage-opt size 是否可用(进程内缓存,首次组 spec 时探测一次)。"""
        if self._storage_opt_usable is None:
            self._storage_opt_usable = self._probe_storage_opt_support()
        return self._storage_opt_usable

    def _probe_storage_opt_support(self) -> bool:
        """用 docker info 判定,不依赖任何报错文案。

        返回 False 的是确定不支持组合(vfs driver;overlay2 但底层是 overlayfs/
        tmpfs);返回 True 只是"可能支持"——overlay2+xfs 是否挂 pquota、ext4 是否
        开 project quota,docker info 看不出来,留给 _create_container 的盲重试
        在首次真实 create 时裁决。info 本身不可用(daemon 未就绪等)时不预判。
        """
        try:
            info = self.client.info()
        except Exception:
            return True
        driver = str((info or {}).get("Driver") or "").lower()
        if driver == "vfs":
            return False
        if driver == "overlay2":
            backing = ""
            for pair in (info or {}).get("DriverStatus") or []:
                if (
                    isinstance(pair, (list, tuple))
                    and len(pair) == 2
                    and str(pair[0]).strip().lower() == "backing filesystem"
                ):
                    backing = str(pair[1]).strip().lower()
            if backing in ("overlayfs", "tmpfs"):
                return False
        # devicemapper / zfs / btrfs / windowsfilter / 未知 driver:按支持处理,
        # 不支持的由 create 盲重试兜底。
        return True

    def _create_container(self, spec: dict[str, Any]) -> Any:
        """Create with storage-opt fallback: 失败时摘除该键重试一次(不依赖报错文案)。

        带 storage_opt 的 create 失败即摘掉重试:重试成功说明失败由 storage_opt
        引起(dockerd 对不支持的 driver 必然拒绝该项),进程内降级不再携带;重试
        也失败说明根因与 storage_opt 无关(镜像缺失/网络不存在/资源不足等),
        不降级、抛出重试错误(与首错同根因,链上首错)。误伤面仅剩"瞬时故障下
        偶发降级"——代价是丢可写层软上限,内存/CPU/PID 与软配额仍然生效。
        """
        try:
            return self.client.containers.create(**spec)
        except Exception as error:
            if "storage_opt" not in spec:
                raise
            degraded = {k: v for k, v in spec.items() if k != "storage_opt"}
            try:
                created = self.client.containers.create(**degraded)
            except Exception as retry_error:
                raise retry_error from error
            self._storage_opt_usable = False
            _LOGGER.warning(
                "docker storage driver 不支持 storage-opt size,本进程后续 ensure 不再携带该限制",
            )
            return created

    def _mounts(self, data_path: str) -> list[Any]:
        from docker.types import Mount

        base = data_path.rstrip("/")
        return [
            Mount(target=_WORKSPACE_MOUNT, source=f"{base}/workspace", type="bind", read_only=False),
            Mount(target=_CLAUDE_MOUNT, source=f"{base}/claude", type="bind", read_only=False),
            Mount(target=_ATTACHMENTS_MOUNT, source=f"{base}/attachments", type="bind", read_only=True),
        ]

    def _environment(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        generation: int,
        runtime_env: dict[str, str],
        runner_token: str,
    ) -> dict[str, str]:
        # Platform-owned container control vars: the Runner boot contract and the
        # hardened paths. Laid down LAST so neither the node-level provider_env nor
        # a tenant's per-agent runtime_env can overwrite them.
        platform_env = {
            "MODE": "agent_runner",  # entrypoint.sh dispatches this to the in-container Runner
            "AGENT_RUNNER_TOKEN": runner_token,
            "AGENT_RUNTIME_APP_ID": key.app_id,
            "AGENT_RUNTIME_ROLE": key.role.value,
            "AGENT_RUNTIME_INSTANCE_ID": instance_id,
            "AGENT_RUNTIME_GENERATION": str(generation),
            "AGENT_RUNNER_WORKSPACE": _WORKSPACE_MOUNT,
            "CLAUDE_CONFIG_DIR": _CLAUDE_MOUNT,
            "HOME": f"{_RUNTIME_DIR}/home",
            "TMPDIR": f"{_RUNTIME_DIR}/tmp",
            "XDG_CACHE_HOME": f"{_RUNTIME_DIR}/cache",
            "PIP_CACHE_DIR": f"{_RUNTIME_DIR}/cache/pip",
            "NPM_CONFIG_CACHE": f"{_RUNTIME_DIR}/cache/npm",
            "PATH": f"{_RUNTIME_DIR}/bin:{_VENV_BIN}:/usr/local/bin:/usr/bin:/bin",
        }
        # Provider endpoint/credential overrides. The model proxy uses a placeholder
        # auth token (not real provider auth); credentials arrive only via runtime_env.
        platform_env.update(
            {
                "ANTHROPIC_BASE_URL": self._model_proxy_url,
                "ANTHROPIC_AUTH_TOKEN": self._model_proxy_placeholder_auth,
                "ANTHROPIC_MODEL": self._current_logical_model(),
            }
        )
        forbidden = {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"}
        if forbidden.intersection(runtime_env):
            raise ValueError("runtime_env must not contain provider credentials or endpoint overrides")
        env = dict(runtime_env)
        env.update(platform_env)
        # Container→Node outbound callback endpoint (A1/B2: reuses ``AGENT_RUNNER_TOKEN``
        # as the outbound credential, no third token). Only laid down when a callback
        # URL is configured so a Node without callbacks never injects a dangling key.
        if self._node_callback_url:
            env["AGENT_NODE_CALLBACK_URL"] = container_view_node_url(
                self._node_callback_url, runner_network=self._runner_network
            )
        return env


def _container_identity(container: Any, node_id: str | None) -> RuntimePhysicalIdentity | None:
    if not node_id:
        return None
    labels = getattr(container, "labels", {}) or {}
    try:
        return RuntimePhysicalIdentity(
            node_id=node_id,
            app_id=labels[_APP_LABEL],
            runtime_role=RuntimeRole(labels[_ROLE_LABEL]),
            instance_id=labels[_INSTANCE_LABEL],
            generation=int(labels[_GENERATION_LABEL]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def detect_container_network(client: Any, *, excluded_network: str) -> str | None:
    """Return this process container's first non-proxy Docker network, if any."""
    import socket

    try:
        container = client.containers.get(socket.gethostname())
        container.reload()
    except Exception:
        return None
    networks = ((getattr(container, "attrs", {}) or {}).get("NetworkSettings") or {}).get("Networks") or {}
    for name in networks:
        if name == excluded_network:
            continue
        network = client.networks.get(name)
        network.reload()
        if not (getattr(network, "attrs", {}) or {}).get("Internal", False):
            return str(name)
    return None


def container_view_node_url(node_url: str, *, runner_network: str | None) -> str:
    """Translate a control-plane Node URL into the address an App container reaches.

    The Node's ``AGENT_NODE_INTERNAL_URL`` is written for the control plane (the
    host-side Console API / worker / same-host processes): on a dedicated node it
    is an in-bridge IP, and in dev-hybrid it is the host's own loopback
    (``127.0.0.1``). An App container sits in its own network namespace, so the
    loopback form points at the container itself, not the host. When the Node runs
    as a host process (``runner_network is None``) a loopback host must be replaced
    with Docker Desktop's host gateway before the URL is injected so the container's
    outbound tool-call / completion callbacks can reach the Node. When the Node is
    itself a container on the shared runner bridge (``runner_network`` set), the
    URL already names an address the App container can reach and is passed through.
    """
    if runner_network is not None:
        return node_url
    parts = urlsplit(node_url)
    if parts.hostname in _LOOPBACK_HOSTS:
        netloc = parts.netloc.replace(parts.hostname, _HOST_GATEWAY, 1)
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    return node_url


def ensure_internal_network(client: Any, network_name: str) -> str:
    """Idempotently ensure the proxy-only internal bridge and return its gateway IP."""
    try:
        network = client.networks.get(network_name)
    except Exception as error:
        if error.__class__.__name__ != "NotFound":
            raise
        network = client.networks.create(network_name, driver="bridge", internal=True, check_duplicate=True)
    network.reload()
    attrs = getattr(network, "attrs", {}) or {}
    if not attrs.get("Internal") or attrs.get("Driver") != "bridge":
        raise RuntimeError(f"Docker network {network_name} is not an internal bridge")
    configurations = (attrs.get("IPAM") or {}).get("Config") or []
    gateways = [item.get("Gateway") for item in configurations if isinstance(item, dict) and item.get("Gateway")]
    if len(gateways) != 1:
        raise RuntimeError(f"Docker network {network_name} must have exactly one gateway")
    return str(gateways[0])


def _health_bit(state: dict[str, Any]) -> bool | None:
    health = state.get("Health") or {}
    status = health.get("Status")
    if not status:
        return None
    return status == "healthy"


def _network_endpoint(attrs: dict[str, Any], network_name: str | None) -> str | None:
    if not network_name:
        return None
    endpoint = ((attrs.get("NetworkSettings") or {}).get("Networks") or {}).get(network_name) or {}
    address = endpoint.get("IPAddress")
    return f"{address}:8080" if address else None


def _loopback_endpoint(attrs: dict[str, Any]) -> str | None:
    ports = (attrs.get("NetworkSettings") or {}).get("Ports") or {}
    bindings = ports.get(_RUNNER_PORT) or []
    for binding in bindings:
        host_ip = binding.get("HostIp")
        host_port = binding.get("HostPort")
        if host_ip == "127.0.0.1" and host_port:
            return f"127.0.0.1:{host_port}"
    return None


# --- composition helpers (docker-dependent, so they live behind this boundary) --


def create_docker_client() -> Any:
    """Create a docker client from the ambient environment (Node Agent host).

    Kept here so the ``import docker`` boundary holds: entrypoints call this
    instead of importing docker-py themselves.
    """
    import docker

    return docker.from_env()


class DockerContainerIndex:
    """Label-based lookup of an App's container id (Task 8 ContainerManager index)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    async def find(
        self,
        key: RuntimeInstanceKey,
        instance_id: str | None = None,
        generation: int | None = None,
    ) -> IndexedContainer | None:
        import asyncio

        return await asyncio.to_thread(self._find_blocking, key, instance_id, generation)

    def _find_blocking(
        self,
        key: RuntimeInstanceKey,
        instance_id: str | None,
        generation: int | None,
    ) -> IndexedContainer | None:
        labels = [f"{_APP_LABEL}={key.app_id}", f"{_ROLE_LABEL}={key.role.value}"]
        if instance_id is not None:
            labels.append(f"{_INSTANCE_LABEL}={instance_id}")
        if generation is not None:
            labels.append(f"{_GENERATION_LABEL}={generation}")
        containers = self._client.containers.list(all=True, filters={"label": labels})
        if len(containers) > 1:
            raise RuntimeError(f"multiple containers found for {key.app_id}/{key.role.value}")
        if not containers:
            return None
        container = containers[0]
        container.reload()
        return IndexedContainer(runtime_id=container.id, data_path=_container_data_path(container))


def _container_data_path(container: Any) -> str:
    mounts = (getattr(container, "attrs", {}) or {}).get("Mounts") or []
    sources = {mount.get("Destination"): mount.get("Source") for mount in mounts if isinstance(mount, dict)}
    workspace = sources.get(_WORKSPACE_MOUNT)
    claude = sources.get(_CLAUDE_MOUNT)
    if not isinstance(workspace, str) or not isinstance(claude, str):
        raise RuntimeError(f"container {container.id} has no trusted Agent data mounts")
    workspace_root = workspace.removesuffix("/workspace")
    claude_root = claude.removesuffix("/claude")
    if workspace_root == workspace or claude_root == claude or workspace_root != claude_root:
        raise RuntimeError(f"container {container.id} has inconsistent Agent data mounts")
    return workspace_root


class DockerContainerCleaner:
    """Removes leftover ``agentforge-app`` containers on Node Agent startup.

    Host data directories are bind-mounted and are NOT removed — only the
    containers are, so a restart rebuilds cleanly without orphaned containers.
    """

    def __init__(
        self, client: Any, identity_forget: Any | None = None, node_id: str | Callable[[], str | None] | None = None
    ) -> None:
        self._client = client
        self._identity_forget = identity_forget
        self._node_id = node_id

    async def remove_labelled(self) -> list[str]:
        import asyncio

        return await asyncio.to_thread(self._remove_labelled_blocking)

    def _remove_labelled_blocking(self) -> list[str]:
        removed: list[str] = []
        node_id = self._node_id() if callable(self._node_id) else self._node_id
        for container in self._client.containers.list(all=True, filters={"label": _APP_LABEL}):
            raw_app_id = (container.labels or {}).get(_APP_LABEL, container.id)
            identity = _container_identity(container, node_id)
            container.remove(force=True)
            if identity is not None and self._identity_forget is not None:
                self._identity_forget(identity)
            removed.append(str(raw_app_id))
        return removed

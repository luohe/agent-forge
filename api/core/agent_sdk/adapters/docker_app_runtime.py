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
- network: publish 8080 to a random ``127.0.0.1`` host port only.
- env: per-container Bearer token, Provider credentials (injected at runtime,
  never persisted), and the cwd / CLAUDE_CONFIG_DIR / HOME / TMPDIR /
  XDG_CACHE_HOME / PATH / pip / npm targets that keep Bash-installed deps runnable.
- labels: ``agentforge-app={app_id}`` for discovery and startup cleanup.
"""

from __future__ import annotations

from typing import Any

from core.agent_sdk.application.contracts import RuntimeRef, RuntimeStatus
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.agent_sdk.node.container_manager import IndexedContainer

# Container-internal fixed paths (Task 0 freeze / G-11 / G-9).
_WORKSPACE_MOUNT = "/app-data/workspace"
_CLAUDE_MOUNT = "/app-data/claude"
_ATTACHMENTS_MOUNT = "/app-data/attachments"
_RUNTIME_DIR = "/app-data/runtime"
_CONTAINER_UID = 1001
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


class DockerAppRuntime:
    """Docker-backed :class:`AppRuntime`: one hardened container per App."""

    def __init__(
        self,
        *,
        client: Any,
        image: str,
        runner_token: str,
        provider_env: dict[str, str] | None = None,
        default_layer_size: str = _DEFAULT_LAYER_SIZE,
        node_callback_url: str | None = None,
        node_control_token: str | None = None,
    ) -> None:
        self.client = client
        self._image = image
        self._runner_token = runner_token
        self._provider_env = dict(provider_env or {})
        self._default_layer_size = default_layer_size
        self._node_callback_url = node_callback_url
        self._node_control_token = node_control_token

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
        container = self.client.containers.create(
            **self._container_spec(key, instance_id, data_path, generation, runtime_env or {})
        )
        container.start()
        return RuntimeRef(runtime_backend=_RUNTIME_BACKEND, runtime_id=container.id)

    async def start(self, runtime_id: str) -> None:
        self.client.containers.get(runtime_id).start()

    async def stop(self, runtime_id: str) -> None:
        self.client.containers.get(runtime_id).stop()

    async def destroy(self, runtime_id: str) -> None:
        self.client.containers.get(runtime_id).remove(force=True)

    async def inspect(self, runtime_id: str) -> RuntimeStatus:
        container = self.client.containers.get(runtime_id)
        container.reload()
        attrs = getattr(container, "attrs", {}) or {}
        state = attrs.get("State", {})
        running = state.get("Status") == "running"
        healthy = _health_bit(state)
        endpoint = _loopback_endpoint(attrs)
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
    ) -> dict[str, Any]:
        return {
            "image": self._image,
            "name": f"agentforge-{key.app_id}-{key.role.value}",
            "detach": True,
            "user": f"{_CONTAINER_UID}:{_CONTAINER_UID}",
            "read_only": False,
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "mem_limit": _MEM_LIMIT,
            "nano_cpus": _NANO_CPUS,
            "pids_limit": _PIDS_LIMIT,
            "storage_opt": {"size": self._default_layer_size},
            "mounts": self._mounts(data_path),
            "ports": {_RUNNER_PORT: ("127.0.0.1", None)},  # random loopback host port
            "environment": self._environment(key, instance_id, generation, runtime_env),
            "labels": {
                _APP_LABEL: key.app_id,
                _ROLE_LABEL: key.role.value,
                _GENERATION_LABEL: str(generation),
                _INSTANCE_LABEL: instance_id,
            },
            "log_config": {"type": "json-file", "config": {"max-size": "10m", "max-file": "3"}},
        }

    def _mounts(self, data_path: str) -> list[Any]:
        from docker.types import Mount

        base = data_path.rstrip("/")
        return [
            Mount(target=_WORKSPACE_MOUNT, source=f"{base}/workspace", type="bind", read_only=False),
            Mount(target=_CLAUDE_MOUNT, source=f"{base}/claude", type="bind", read_only=False),
            Mount(target=_ATTACHMENTS_MOUNT, source=f"{base}/attachments", type="bind", read_only=True),
        ]

    def _environment(
        self, key: RuntimeInstanceKey, instance_id: str, generation: int, runtime_env: dict[str, str]
    ) -> dict[str, str]:
        # Platform-owned container control vars: the Runner boot contract and the
        # hardened paths. Laid down LAST so neither the node-level provider_env nor
        # a tenant's per-agent runtime_env can overwrite them.
        platform_env = {
            "MODE": "agent_runner",  # entrypoint.sh dispatches this to the in-container Runner
            "AGENT_RUNNER_TOKEN": self._runner_token,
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
        if self._node_callback_url:
            platform_env["AGENT_NODE_CALLBACK_URL"] = self._node_callback_url
        if self._node_control_token:
            platform_env["AGENT_NODE_CONTROL_TOKEN"] = self._node_control_token
        env: dict[str, str] = {}
        # Node-level provider credentials (fallback), then the per-agent increment
        # (tenant key/model/declared vars) which overrides the shared node key,
        # then the platform vars which nothing may override.
        env.update(self._provider_env)
        # Auth is mutually exclusive: ANTHROPIC_API_KEY (x-api-key) vs
        # ANTHROPIC_AUTH_TOKEN (bearer). When the per-agent increment supplies one
        # kind, drop the node-level fallback of the OTHER kind — otherwise both
        # would coexist in the container and the CLI's choice is undefined
        # (e.g. a tenant gateway token beside a stale host x-api-key).
        if "ANTHROPIC_AUTH_TOKEN" in runtime_env:
            env.pop("ANTHROPIC_API_KEY", None)
        elif "ANTHROPIC_API_KEY" in runtime_env:
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
        env.update(runtime_env)
        env.update(platform_env)
        return env


def _health_bit(state: dict[str, Any]) -> bool | None:
    health = state.get("Health") or {}
    status = health.get("Status")
    if not status:
        return None
    return status == "healthy"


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

    def __init__(self, client: Any) -> None:
        self._client = client

    async def remove_labelled(self) -> list[str]:
        import asyncio

        return await asyncio.to_thread(self._remove_labelled_blocking)

    def _remove_labelled_blocking(self) -> list[str]:
        removed: list[str] = []
        for container in self._client.containers.list(all=True, filters={"label": _APP_LABEL}):
            app_id = (container.labels or {}).get(_APP_LABEL, container.id)
            container.remove(force=True)
            removed.append(app_id)
        return removed

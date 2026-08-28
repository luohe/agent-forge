"""Agent Node entrypoint — the App node's systemd process (§4, G-8/G-10/G-12).

Composition root for the Node Agent. It runs on a dedicated App node's host
(systemd, host root — G-8) and never runs the Console API. It assembles the Task
7 Docker runtime, the Task 8 node components (container manager, file store,
heartbeat, runner proxy), and the Task 9 HTTP surface, then serves it on the
control-plane-only network.

Docker access stays behind the Task 7 adapter's factories (``create_docker_client``
/ ``DockerContainerIndex`` / ``DockerContainerCleaner``) so this module does not
``import docker`` and the import-boundary scan holds. Provider credentials and the
Runner Bearer token are injected into each container at create time by the Docker
runtime — never persisted here.
"""

from __future__ import annotations

import os
import shutil

from aiohttp import web

from core.agent_sdk.adapters.docker_app_runtime import (
    DockerAppRuntime,
    DockerContainerCleaner,
    DockerContainerIndex,
    create_docker_client,
)
from core.agent_sdk.node.container_manager import ContainerManager
from core.agent_sdk.node.http_surface import create_node_app
from core.agent_sdk.node.local_file_store import LocalFileStore


def sample_resources(apps_root: str) -> dict[str, float | int]:
    """Sample host disk/cpu/mem water-marks for the heartbeat (best-effort)."""
    import psutil

    usage = shutil.disk_usage(apps_root)
    disk_free_pct = (usage.free / usage.total * 100.0) if usage.total else 0.0
    return {
        "disk_free_pct": round(disk_free_pct, 2),
        "disk_free_gb": round(usage.free / (1024**3), 2),
        "cpu_pct": psutil.cpu_percent(interval=None),
        "mem_pct": psutil.virtual_memory().percent,
    }


def build_node_app(*, runner_token: str) -> web.Application:
    """Assemble the Node Agent app from configuration and the Docker runtime."""
    from configs import dify_config

    node_id = os.environ.get("AGENT_NODE_ID") or getattr(dify_config, "AGENT_NODE_ID", None)
    if not node_id:
        raise SystemExit("AGENT_NODE_ID is required for the Node Agent")

    apps_root = getattr(dify_config, "AGENT_NODE_APPS_ROOT", "/data/agent-apps")
    image = getattr(dify_config, "AGENT_APP_IMAGE", "agentforge-app:latest")
    layer_size = getattr(dify_config, "AGENT_APP_DEFAULT_LAYER_SIZE", "2G")

    docker_client = create_docker_client()
    runtime = DockerAppRuntime(
        client=docker_client,
        image=image,
        runner_token=runner_token,
        provider_env=_provider_env(),
        default_layer_size=layer_size,
    )
    manager = ContainerManager(runtime=runtime, index=DockerContainerIndex(docker_client))
    cleaner = DockerContainerCleaner(docker_client)

    def file_store_factory(app_id: str) -> LocalFileStore:
        return LocalFileStore(app_id=app_id, data_path=f"{apps_root.rstrip('/')}/{app_id}")

    return create_node_app(
        node_id=node_id,
        container_manager=manager,
        runner_proxy=_build_runner_proxy(),
        file_store_factory=file_store_factory,
        apps_root=apps_root,
        container_cleaner=cleaner,
    )


def _provider_env() -> dict[str, str]:
    """Provider credentials forwarded into each container (runtime-injected only)."""
    keys = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")
    return {key: os.environ[key] for key in keys if os.environ.get(key)}


def _build_runner_proxy():
    # The concrete Runner HTTP client (aiohttp to the container's 127.0.0.1 port)
    # is constructed per request from the container endpoint; a placeholder proxy
    # is wired at the surface. Real client wiring is validated in the target
    # environment (Task 14).
    from core.agent_sdk.node.runner_proxy import RunnerProxy

    return RunnerProxy(client=_UnconfiguredRunnerClient())


class _UnconfiguredRunnerClient:
    """Guard client: real Runner HTTP wiring is environment-specific (Task 14)."""

    async def stream_sse(self, path: str, body: dict):
        if False:  # pragma: no cover - makes this an async generator without a live yield
            yield b""
        raise RuntimeError("runner client not configured; wire the container endpoint (Task 14)")

    async def upload(self, path: str, filename: str, content: bytes) -> dict:
        raise RuntimeError("runner client not configured; wire the container endpoint (Task 14)")


def main() -> None:
    from configs import dify_config

    runner_token = os.environ.get("AGENT_RUNNER_TOKEN")
    if not runner_token:
        raise SystemExit("AGENT_RUNNER_TOKEN is required (per-container Bearer token)")

    host = getattr(dify_config, "AGENT_NODE_BIND_HOST", "0.0.0.0")
    port = int(getattr(dify_config, "AGENT_NODE_BIND_PORT", 8100))
    web.run_app(build_node_app(runner_token=runner_token), host=host, port=port)


if __name__ == "__main__":
    main()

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
from pathlib import Path

from aiohttp import web

from core.agent_sdk.adapters.docker_app_runtime import (
    DockerAppRuntime,
    DockerContainerCleaner,
    DockerContainerIndex,
    create_docker_client,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.agent_sdk.node.container_manager import ContainerManager
from core.agent_sdk.node.http_surface import create_node_app
from core.agent_sdk.node.workspace.secure_posix_store import SecurePosixWorkspaceStore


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


def build_node_app(*, runner_token: str, control_token: str | None = None) -> web.Application:
    """Assemble the Node Agent app from configuration and the Docker runtime."""
    from configs import dify_config

    control_token = control_token or dify_config.AGENT_NODE_CONTROL_TOKEN
    if not control_token:
        raise SystemExit("AGENT_NODE_CONTROL_TOKEN is required for Node HTTP authentication")

    node_id = os.environ.get("AGENT_NODE_ID") or getattr(dify_config, "AGENT_NODE_ID", None)
    if not node_id:
        raise SystemExit("AGENT_NODE_ID is required for the Node Agent")

    internal_url = os.environ.get("AGENT_NODE_INTERNAL_URL") or getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
    if not internal_url:
        raise SystemExit("AGENT_NODE_INTERNAL_URL is required so the control plane can reach this node")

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
        node_callback_url=internal_url,
        node_control_token=control_token,
    )
    manager = ContainerManager(runtime=runtime, index=DockerContainerIndex(docker_client))
    cleaner = DockerContainerCleaner(docker_client)

    def file_store_factory(key: RuntimeInstanceKey, data_path: str | None) -> SecurePosixWorkspaceStore:
        if not data_path:
            raise ValueError("local_data_path is required")
        return SecurePosixWorkspaceStore(root=Path(data_path) / "workspace")

    def attachment_store_factory(key: RuntimeInstanceKey, data_path: str, scope: object):
        # Imported here so the HTTP wiring remains mergeable while the attachment
        # domain/store lands independently on the main branch.
        from core.agent_sdk.node.attachment_store import NodeAttachmentStore

        return NodeAttachmentStore(root=Path(data_path), scope=scope)

    import redis

    from core.agent_sdk.adapters.redis_attachment_upload_store import RedisAttachmentUploadStore

    app = create_node_app(
        node_id=node_id,
        container_manager=manager,
        runner_proxy=_build_runner_proxy(
            locator=manager, node_id=node_id, apps_root=apps_root, runner_token=runner_token
        ),
        file_store_factory=file_store_factory,
        attachment_store_factory=attachment_store_factory,
        attachment_state_store=RedisAttachmentUploadStore(redis.from_url(_redis_url(dify_config))),
        control_token=control_token,
        apps_root=apps_root,
        workspace_file_max_bytes=dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
        container_cleaner=cleaner,
    )
    _attach_heartbeat(app, node_id=node_id, internal_url=internal_url, apps_root=apps_root)
    return app


def _attach_heartbeat(app: web.Application, *, node_id: str, internal_url: str, apps_root: str) -> None:
    """Register this node online and beat its water-mark for the whole app lifetime.

    Without this the ``nodes`` table stays empty and the control plane's
    ``PgNodeScheduler`` can never pick this node (the missing Task 8/9 wiring).
    The sync engine is configured here so the registrar's ``asyncio.to_thread``
    write has a session factory.
    """
    import redis.asyncio as aioredis
    from sqlalchemy import create_engine

    from configs import dify_config
    from core.agent_sdk.adapters.pg_node_registrar import PgNodeRegistrar
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from core.agent_sdk.node.heartbeat import Heartbeat, NodeIdentity
    from core.db.session_factory import SessionFactory, configure_session_factory

    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_size=5, max_overflow=5)
    configure_session_factory(engine)

    heartbeat = Heartbeat(
        identity=NodeIdentity(node_id=node_id, internal_url=internal_url),
        redis_state=RedisRuntimeState(aioredis.from_url(_redis_url(dify_config))),
        registrar=PgNodeRegistrar(session_factory=SessionFactory.create_session),
        resource_sampler=lambda: sample_resources(apps_root),
    )

    async def _on_startup(_app: web.Application) -> None:
        await heartbeat.start()

    async def _on_cleanup(_app: web.Application) -> None:
        await heartbeat.stop()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)


def _redis_url(config: object) -> str:
    from core.agent_sdk.node.redis_url import build_redis_url

    return build_redis_url(config)


def _provider_env() -> dict[str, str]:
    """Provider credentials forwarded into each container (runtime-injected only)."""
    keys = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL")
    return {key: os.environ[key] for key in keys if os.environ.get(key)}


def _build_runner_proxy(*, locator, node_id: str, apps_root: str, runner_token: str):
    """Wire the real aiohttp Runner client behind the topology-aware RunnerProxy."""
    from core.agent_sdk.adapters.runner_http_client import RunnerHttpClient
    from core.agent_sdk.node.runner_proxy import RunnerProxy

    return RunnerProxy(
        client=RunnerHttpClient(runner_token=runner_token),
        locator=locator,
        node_id=node_id,
        apps_root=apps_root,
    )


def main() -> None:
    from configs import dify_config

    runner_token = os.environ.get("AGENT_RUNNER_TOKEN")
    if not runner_token:
        raise SystemExit("AGENT_RUNNER_TOKEN is required (per-container Bearer token)")
    control_token = os.environ.get("AGENT_NODE_CONTROL_TOKEN") or dify_config.AGENT_NODE_CONTROL_TOKEN
    if not control_token:
        raise SystemExit("AGENT_NODE_CONTROL_TOKEN is required for Node HTTP authentication")

    host = getattr(dify_config, "AGENT_NODE_BIND_HOST", "0.0.0.0")
    port = int(getattr(dify_config, "AGENT_NODE_BIND_PORT", 8100))
    web.run_app(build_node_app(runner_token=runner_token, control_token=control_token), host=host, port=port)


if __name__ == "__main__":
    main()

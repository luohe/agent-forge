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

import asyncio
import os
import shutil
from pathlib import Path

from aiohttp import web

from core.agent_sdk.adapters.docker_app_runtime import (
    DockerAppRuntime,
    DockerContainerCleaner,
    DockerContainerIndex,
    RunnerTokenStore,
    create_docker_client,
    detect_container_network,
    ensure_internal_network,
)
from core.agent_sdk.application.attachments.contracts import AttachmentScope
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.agent_sdk.node.container_manager import ContainerManager
from core.agent_sdk.node.http_surface import create_node_app

_MODEL_IDENTITY_FORGET = web.AppKey("model_identity_forget", object)
_MODEL_HTTP_HANDLER = web.AppKey("model_http_handler", object)
from core.agent_sdk.node.workspace.secure_posix_store import SecurePosixWorkspaceStore

# The Flask app instance created during node startup. Knowledge retrieval runs
# dify's ``DatasetRetrieval`` stack in a worker thread, which needs a Flask app
# context (``current_app``) that aiohttp handlers do not provide. We hold it here
# so the retrieval handler can wrap its thread in ``flask_app.app_context()``.
_flask_app = None


def _set_flask_app(app) -> None:
    global _flask_app
    _flask_app = app


def _get_flask_app():
    return _flask_app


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


def _initialize_node_extensions() -> None:
    """Initialize process-global storage, Redis and database adapters required by Node services."""
    from app_factory import create_flask_app_with_configs
    from extensions import ext_database, ext_redis, ext_storage

    flask_app = create_flask_app_with_configs()
    ext_database.init_app(flask_app)
    ext_redis.init_app(flask_app)
    ext_storage.init_app(flask_app)
    # 独立 Node 进程不经 Flask 全量扩展挂载登录；需要单独补齐 SECRET_KEY 兜底：
    # 若 .env 未显式配置，则生成并持久化（与 API 进程的 ext_set_secretkey 一致的语义）。
    from configs import dify_config
    from configs.secret_key import resolve_secret_key

    if not dify_config.SECRET_KEY:
        dify_config.SECRET_KEY = resolve_secret_key("")
    _set_flask_app(flask_app)


def build_node_app(
    *,
    runner_token: str | None = None,
    control_token: str | None = None,
    docker_client=None,
    model_proxy_gateway: str | None = None,
    identity_forget=None,
) -> web.Application:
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

    docker_client = docker_client or create_docker_client()
    if model_proxy_gateway is None:
        gateway = ensure_internal_network(docker_client, dify_config.AGENT_NODE_MODEL_PROXY_NETWORK)
        model_proxy_gateway = f"http://{gateway}:{dify_config.AGENT_NODE_MODEL_PROXY_BIND_PORT}"
    runner_tokens = RunnerTokenStore()
    runner_network = detect_container_network(
        docker_client, excluded_network=dify_config.AGENT_NODE_MODEL_PROXY_NETWORK
    )
    runtime = DockerAppRuntime(
        client=docker_client,
        image=image,
        runner_token=runner_token,
        default_layer_size=layer_size,
        node_callback_url=internal_url,
        model_proxy_network=dify_config.AGENT_NODE_MODEL_PROXY_NETWORK,
        runner_network=runner_network,
        model_proxy_url=model_proxy_gateway,
        model_proxy_default_model=dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL,
        node_id=node_id,
        identity_forget=identity_forget,
        runner_tokens=runner_tokens,
    )
    manager = ContainerManager(runtime=runtime, index=DockerContainerIndex(docker_client))
    cleaner = DockerContainerCleaner(docker_client, identity_forget=identity_forget, node_id=node_id)

    def file_store_factory(key: RuntimeInstanceKey, data_path: str | None) -> SecurePosixWorkspaceStore:
        if not data_path:
            raise ValueError("local_data_path is required")
        return SecurePosixWorkspaceStore(root=Path(data_path) / "workspace")

    def attachment_store_factory(key: RuntimeInstanceKey, data_path: str, scope: AttachmentScope):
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
            locator=manager, node_id=node_id, apps_root=apps_root, runner_tokens=runner_tokens
        ),
        file_store_factory=file_store_factory,
        attachment_store_factory=attachment_store_factory,
        attachment_state_store=RedisAttachmentUploadStore(redis.from_url(_redis_url(dify_config))),
        control_token=control_token,
        runner_tokens=runner_tokens,
        apps_root=apps_root,
        workspace_file_max_bytes=dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES,
        container_cleaner=cleaner,
        flask_app=_get_flask_app(),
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


def _build_runner_proxy(*, locator, node_id: str, apps_root: str, runner_tokens: RunnerTokenStore):
    """Select a generation-bound Runner credential for every target runtime."""
    from core.agent_sdk.adapters.runner_http_client import RunnerHttpClient
    from core.agent_sdk.node.runner_proxy import RunnerProxy

    def client_for_runtime(key, instance_id: str, generation: int):
        return RunnerHttpClient(runner_token=runner_tokens.get(key, instance_id, generation))

    return RunnerProxy(
        client=None,
        locator=locator,
        node_id=node_id,
        apps_root=apps_root,
        client_for_runtime=client_for_runtime,
    )


def build_model_proxy_app(*, docker_client=None) -> web.Application:
    """Build the Node-local runtime-facing listener using the existing Node DB connection."""
    from configs import dify_config
    from core.agent_sdk.node.model_proxy.adapters.docker_identity import DockerContainerIdentityResolver
    from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
    from core.agent_sdk.node.model_proxy.adapters.sql_credentials import SqlCredentialRepository
    from core.agent_sdk.node.model_proxy.adapters.sql_runtime_model import CurrentRuntimeModelResolver
    from core.agent_sdk.node.model_proxy.adapters.ssrf_litellm import create_ssrf_litellm_handler
    from core.agent_sdk.node.model_proxy.http_surface import create_model_proxy_app
    from core.db.session_factory import SessionFactory

    node_id = dify_config.AGENT_NODE_ID
    if not node_id:
        raise SystemExit("AGENT_NODE_ID is required for the Node model proxy")
    resolver = DockerContainerIdentityResolver(
        client=docker_client or create_docker_client(),
        network=dify_config.AGENT_NODE_MODEL_PROXY_NETWORK,
        node_id=node_id,
    )
    http_handler = create_ssrf_litellm_handler()
    app = create_model_proxy_app(
        identity_resolver=resolver,
        model_resolver=CurrentRuntimeModelResolver(
            session_factory=SessionFactory.create_session,
            max_concurrency=dify_config.AGENT_NODE_MODEL_PROXY_DB_CONCURRENCY,
        ),
        credential_repository=SqlCredentialRepository(
            session_factory=SessionFactory.create_session,
            max_concurrency=dify_config.AGENT_NODE_MODEL_PROXY_DB_CONCURRENCY,
        ),
        adapter=LiteLLMMessagesAdapter(
            first_response_timeout_seconds=dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS,
            http_handler=http_handler,
        ),
        request_body_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES,
        stream_timeout_seconds=dify_config.AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS,
        response_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES,
        stream_event_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES,
    )
    app[_MODEL_IDENTITY_FORGET] = resolver.forget
    app[_MODEL_HTTP_HANDLER] = http_handler

    async def close_model_adapters(_app: web.Application) -> None:
        await http_handler.close()

    app.on_cleanup.append(close_model_adapters)
    return app


def _build_health_app() -> web.Application:
    """Minimal liveness surface for platform probes (行云健康检查走 :80/health)。

    与 :8100 控制面的 /health 同进程同事件循环,语义等同;单独开端口是为了
    不暴露控制面路由。默认不启用,由 AGENT_NODE_HEALTH_PORT 打开(DinD 镜像设 80,
    本地开发非 root 绑 80 会失败所以默认关闭)。
    """

    async def _ok(_request: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_get("/health", _ok)
    return app


async def _serve_apps(*, control_token: str) -> None:
    from configs import dify_config

    docker_client = create_docker_client()
    gateway_ip = ensure_internal_network(docker_client, dify_config.AGENT_NODE_MODEL_PROXY_NETWORK)
    proxy_gateway = dify_config.AGENT_NODE_MODEL_PROXY_URL or (
        f"http://{gateway_ip}:{dify_config.AGENT_NODE_MODEL_PROXY_BIND_PORT}"
    )
    proxy_app = build_model_proxy_app(docker_client=docker_client)
    identity_forget = proxy_app[_MODEL_IDENTITY_FORGET]
    proxy_runner = web.AppRunner(proxy_app)
    control_runner = web.AppRunner(
        build_node_app(
            control_token=control_token,
            docker_client=docker_client,
            model_proxy_gateway=proxy_gateway,
            identity_forget=identity_forget,
        )
    )
    health_runner = web.AppRunner(_build_health_app()) if dify_config.AGENT_NODE_HEALTH_PORT else None
    try:
        await control_runner.setup()
        bind_host = dify_config.AGENT_NODE_MODEL_PROXY_BIND_HOST or gateway_ip
        await proxy_runner.setup()
        await web.TCPSite(proxy_runner, bind_host, dify_config.AGENT_NODE_MODEL_PROXY_BIND_PORT).start()
        await web.TCPSite(control_runner, dify_config.AGENT_NODE_BIND_HOST, dify_config.AGENT_NODE_BIND_PORT).start()
        if health_runner is not None:
            await health_runner.setup()
            await web.TCPSite(health_runner, "0.0.0.0", dify_config.AGENT_NODE_HEALTH_PORT).start()
        await asyncio.Event().wait()
    finally:
        try:
            if health_runner is not None:
                await health_runner.cleanup()
            await proxy_runner.cleanup()
        finally:
            await control_runner.cleanup()


def main() -> None:
    import logging

    from configs import dify_config

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    control_token = os.environ.get("AGENT_NODE_CONTROL_TOKEN") or dify_config.AGENT_NODE_CONTROL_TOKEN
    if not control_token:
        raise SystemExit("AGENT_NODE_CONTROL_TOKEN is required for Node HTTP authentication")
    _initialize_node_extensions()
    asyncio.run(_serve_apps(control_token=control_token))


if __name__ == "__main__":
    main()

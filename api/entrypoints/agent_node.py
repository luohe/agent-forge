"""Agent Node entrypoint — the App node's systemd process (§4, G-8/G-10/G-12).

Composition root for the Node Agent. It runs on a dedicated App node's host
(systemd, host root — G-8) and never runs the Console API. It assembles the Task
7 Docker runtime, the Task 8 node components (container manager, file store,
heartbeat, runner proxy), and the Task 9 HTTP surface, then serves it on the
control-plane-only network.

agent-node-logical-binding (infra TRD §2/§4/§5/§6): the process boots with only
a bootstrap *physical* identity (``AGENT_NODE_PHYSICAL_ID`` + internal URL) and
creates ONE process-shared ``NodeSelfConfig`` holder. Register / config-pull
fold the business binding (logical node id, service state, platform config) into
that holder; the Docker runtime, the model proxy and the heartbeat all read
``effective_node_id`` / ``platform_config`` through it at use time, so binding
and platform-config changes apply without a node restart (AC-3). The holder is
shared between the two aiohttp apps exactly like the existing
``identity_forget`` seam.

Docker access stays behind the Task 7 adapter's factories (``create_docker_client``
/ ``DockerContainerIndex`` / ``DockerContainerCleaner``) so this module does not
``import docker`` and the import-boundary scan holds. Provider credentials and the
Runner Bearer token are injected into each container at create time by the Docker
runtime — never persisted here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from aiohttp import web

logger = logging.getLogger(__name__)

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
from core.agent_sdk.node.http_surface import create_node_app, set_identity_switched_hook
from core.agent_sdk.node.self_config import NodeSelfConfig
from core.agent_sdk.node.workspace.ownership import container_uid_for_host
from core.agent_sdk.node.workspace.secure_posix_store import SecurePosixWorkspaceStore
from core.agent_sdk.node.workspace_backup.scheduler import WorkspaceBackupService

_MODEL_IDENTITY_FORGET = web.AppKey("model_identity_forget", object)
_MODEL_HTTP_HANDLER = web.AppKey("model_http_handler", object)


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


def _create_self_config() -> NodeSelfConfig:
    """Build the process-shared holder from bootstrap env (missing = SystemExit)."""
    from configs import dify_config

    physical_node_id = os.environ.get("AGENT_NODE_PHYSICAL_ID") or getattr(dify_config, "AGENT_NODE_PHYSICAL_ID", None)
    if not physical_node_id:
        raise SystemExit("AGENT_NODE_PHYSICAL_ID is required for the Node Agent")
    internal_url = os.environ.get("AGENT_NODE_INTERNAL_URL") or getattr(dify_config, "AGENT_NODE_INTERNAL_URL", None)
    if not internal_url:
        raise SystemExit("AGENT_NODE_INTERNAL_URL is required so the control plane can reach this node")
    return NodeSelfConfig(physical_node_id=physical_node_id, internal_url=internal_url)


def _platform_value(self_config: NodeSelfConfig, key: str, fallback: Any) -> Any:
    """Read a ② platform-level value from the holder; env value stays the fallback."""
    config = self_config.platform_config
    if not config:
        return fallback
    value = config.get(key)
    return fallback if value is None else value


def build_node_app(
    *,
    runner_token: str | None = None,
    control_token: str | None = None,
    docker_client=None,
    model_proxy_gateway: str | None = None,
    identity_forget=None,
    self_config: NodeSelfConfig | None = None,
) -> web.Application:
    """Assemble the Node Agent app from configuration and the Docker runtime."""
    from configs import dify_config

    control_token = control_token or dify_config.AGENT_NODE_CONTROL_TOKEN
    if not control_token:
        raise SystemExit("AGENT_NODE_CONTROL_TOKEN is required for Node HTTP authentication")

    self_config = self_config or _create_self_config()
    import redis

    if not dify_config.AGENT_NODE_CONTROL_PLANE_URL:
        raise SystemExit("AGENT_NODE_CONTROL_PLANE_URL is required for the Node Agent")

    # Containment root for per-app data dirs. The node now derives each app's
    # local_data_path itself as {apps_root}/{runtime_role}/{app_id} — the worker no
    # longer sends a path on the wire, so there is no cross-node value to match here.
    apps_root = dify_config.AGENT_NODE_APPS_ROOT
    image = dify_config.AGENT_APP_IMAGE
    layer_size = dify_config.AGENT_APP_DEFAULT_LAYER_SIZE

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
        node_callback_url=self_config.internal_url,
        model_proxy_network=dify_config.AGENT_NODE_MODEL_PROXY_NETWORK,
        runner_network=runner_network,
        model_proxy_url=model_proxy_gateway,
        model_proxy_default_model=dify_config.AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL,
        node_id=lambda: self_config.effective_node_id,
        platform_config_provider=lambda: self_config.platform_config,
        identity_forget=identity_forget,
        runner_tokens=runner_tokens,
    )
    from core.agent_sdk.node.workspace_backup.oss import build_snapshot_oss
    from core.agent_sdk.node.workspace_backup.progress import RedisBackupProgressRecorder

    progress_redis = redis.from_url(_redis_url(dify_config))
    # wipe 状态读写共享 aioredis 通道（为节点异步 wipe + 控制面:bound 节点查/停前状态）。
    import redis.asyncio as aioredis

    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState

    wipe_redis_state = RedisRuntimeState(aioredis.from_url(_redis_url(dify_config)))
    backup_service = WorkspaceBackupService(
        apps_root=apps_root,
        self_config=self_config,
        oss_factory=lambda: build_snapshot_oss(self_config.platform_config),
        progress_factory=lambda node_id, app_id, role: RedisBackupProgressRecorder(
            progress_redis, node_id=node_id, app_id=app_id, role=role
        ),
        live_targets_fetcher=_build_live_targets_fetcher(control_token=control_token, self_config=self_config),
    )
    manager = ContainerManager(runtime=runtime, index=DockerContainerIndex(docker_client))
    cleaner = DockerContainerCleaner(
        docker_client, identity_forget=identity_forget, node_id=lambda: self_config.effective_node_id
    )

    workspace_container_uid = container_uid_for_host(dify_config.AGENT_APP_CONTAINER_UID)

    def file_store_factory(key: RuntimeInstanceKey, data_path: str | None) -> SecurePosixWorkspaceStore:
        if not data_path:
            raise ValueError("local_data_path is required")
        return SecurePosixWorkspaceStore(
            root=Path(data_path) / "workspace",
            container_uid=workspace_container_uid,
        )

    def attachment_store_factory(key: RuntimeInstanceKey, data_path: str, scope: AttachmentScope):
        # Imported here so the HTTP wiring remains mergeable while the attachment
        # domain/store lands independently on the main branch.
        from core.agent_sdk.node.attachment_store import NodeAttachmentStore

        return NodeAttachmentStore(root=Path(data_path), scope=scope)

    import redis

    from core.agent_sdk.adapters.console_tool_call import ConsoleToolCallClient
    from core.agent_sdk.adapters.redis_attachment_upload_store import RedisAttachmentUploadStore

    def _apply_self_config(
        bound: bool, logical_id: str | None, ss: str | None, pc: dict[str, Any] | None
    ) -> str | None:
        # A 方案下发: 节点收到控制面推来的完整快照, 原子 fold 进 holder。
        # 身份切换(绑定/解绑)时返回旧 effective_node_id, 由 HTTP 层触发立即收敛
        # (删旧身份 stale keys + 立刻写新身份心跳), 否则返回 None。
        old_node_id = self_config.effective_node_id
        switched = self_config.apply_pull(bound=bound, logical_node_id=logical_id, service_state=ss, platform_config=pc)
        return old_node_id if switched else None

    app = create_node_app(
        node_id=self_config.effective_node_id,
        container_manager=manager,
        runner_proxy=_build_runner_proxy(
            locator=manager, node_id=self_config.effective_node_id, apps_root=apps_root, runner_tokens=runner_tokens
        ),
        file_store_factory=file_store_factory,
        workspace_container_uid=workspace_container_uid,
        attachment_store_factory=attachment_store_factory,
        attachment_state_store=RedisAttachmentUploadStore(redis.from_url(_redis_url(dify_config))),
        control_token=control_token,
        runner_tokens=runner_tokens,
        apps_root=apps_root,
        workspace_file_max_bytes=lambda: _platform_value(
            self_config, "workspace_file_max_bytes", dify_config.AGENT_WORKSPACE_FILE_MAX_BYTES
        ),
        container_cleaner=cleaner,
        redis_state=wipe_redis_state,
        tool_caller=ConsoleToolCallClient(
            control_plane_url=dify_config.AGENT_NODE_CONTROL_PLANE_URL,
            control_token=control_token,
        ),
        platform_config_provider=lambda: self_config.platform_config,
        workspace_backup_service=backup_service,
        service_state=lambda: self_config.service_state,
        self_config_applier=_apply_self_config,
    )
    _attach_heartbeat(app, self_config=self_config, apps_root=apps_root, control_token=control_token)
    _attach_workspace_backup(app, backup_service)
    return app


def _build_live_targets_fetcher(*, control_token: str, self_config: NodeSelfConfig):
    """Fetch the live (app_id, role) backup targets from the console (fix #2).

    The node is DB-decoupled, so liveness is console-authoritative: the sweep
    queries this once per sweep and only snapshots dirs the console says are live.
    Returns ``None`` on any failure — the sweep then skips (closed stance) rather
    than re-snapshotting orphaned dirs.
    """
    import urllib.parse

    import httpx

    from configs import dify_config

    # build_node_app 在调用此前已 SystemExit 校验过 control-plane URL 非空。
    base = (dify_config.AGENT_NODE_CONTROL_PLANE_URL or "").rstrip("/")

    def fetch() -> set[tuple[str, str]] | None:
        url = f"{base}/console/api/agent-nodes/backup-targets?" + urllib.parse.urlencode(
            {"physical_node_id": self_config.physical_node_id}
        )
        with httpx.Client(trust_env=False, timeout=httpx.Timeout(15.0, connect=5.0)) as client:
            response = client.get(url, headers={"Authorization": f"Bearer {control_token}"})
            if response.status_code != 200:
                logger.warning("backup-targets fetch rejected: status=%s body=%r", response.status_code, response.text)
                return None
            try:
                body = response.json()
            except ValueError:
                logger.warning("backup-targets fetch unparseable: %r", response.text)
                return None
        items = body.get("items") if isinstance(body, dict) else None
        if not isinstance(items, list):
            return None
        return {(item["app_id"], item["role"]) for item in items if isinstance(item, dict)}

    return fetch


def _attach_heartbeat(app: web.Application, *, self_config: NodeSelfConfig, apps_root: str, control_token: str) -> None:
    """Register this node online via the console API and beat its water-mark.

    Registration is inverted (agent-node-logical-binding): the registrar posts
    only ``{physical_node_id, internal_url}`` and folds the response's
    self-config into the shared holder — the register response is the only
    bootstrap channel, since periodic config-pull was removed (A 方案下发):
    the console pushes self-config on every change via ``POST /nodes/self-config``.
    """
    import redis.asyncio as aioredis

    from configs import dify_config
    from core.agent_sdk.adapters.http_node_registrar import HttpNodeRegistrar
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from core.agent_sdk.node.heartbeat import Heartbeat

    if not dify_config.AGENT_NODE_CONTROL_PLANE_URL:
        raise SystemExit("AGENT_NODE_CONTROL_PLANE_URL is required for the Node Agent")

    redis_client = aioredis.from_url(_redis_url(dify_config))
    redis_state = RedisRuntimeState(redis_client)

    async def _clean_stale_keys(old_node_id: str) -> None:
        await redis_client.delete(
            redis_state.node_heartbeat_key(old_node_id), redis_state.node_resource_key(old_node_id)
        )

    heartbeat = Heartbeat(
        holder=self_config,
        redis_state=redis_state,
        # CR F6: plumb the same token the HTTP control surface authenticates with —
        # registration/config-pull previously read the env directly, so an injected
        # token desync left the node 401-looping while /health still reported ok.
        registrar=HttpNodeRegistrar(
            control_plane_url=dify_config.AGENT_NODE_CONTROL_PLANE_URL,
            control_token=control_token,
        ),
        key_cleaner=_clean_stale_keys,
        resource_sampler=lambda: sample_resources(apps_root),
    )

    async def _converge_identity_switch(old_node_id: str) -> None:
        # self-config push 触发的身份切换(绑定/解绑): 立即删旧身份 stale keys 并
        # 立刻写新身份心跳, 不等 ≤10s 的 beat tick —— 解绑后真实节点立刻回到资源池。
        # Best-effort: 配置已原子应用, 收敛失败由下一个 beat tick(10s)兜底。
        try:
            await _clean_stale_keys(old_node_id)
            await heartbeat.beat_once()
        except Exception:
            logger.warning(
                "identity-switch convergence failed for old node %s -> %s",
                old_node_id,
                self_config.effective_node_id,
                exc_info=True,
            )

    set_identity_switched_hook(app, _converge_identity_switch)

    async def _on_startup(_app: web.Application) -> None:
        await heartbeat.start()

    async def _on_cleanup(_app: web.Application) -> None:
        await heartbeat.stop()

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)


def _attach_workspace_backup(app: web.Application, service: WorkspaceBackupService) -> None:
    """Start the periodic workspace snapshot scheduler with the app lifecycle.

    The scheduler reads ``AGENT_NODE_WORKSPACE_BACKUP_*`` at each sweep; when
    the switch is off (default) nothing runs and the node only logs. Manual
    snapshot/restore routes stay available whenever the service is available.
    """

    async def _on_startup(_app: web.Application) -> None:
        await service.start_scheduler()

    async def _on_cleanup(_app: web.Application) -> None:
        await service.stop_scheduler()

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


def build_model_proxy_app(*, docker_client=None, self_config: NodeSelfConfig | None = None) -> web.Application:
    """Build the Node-local runtime-facing listener backed by console-delivered bindings.

    The model/credential authority comes from the console binding lazy-pull +
    in-memory cache (ADR-2); the hot path performs zero DB queries, and the Node
    never holds tenant RSA private keys. The limit/timeout fallbacks and the SSRF
    route are env defaults; once the node is bound the holder's platform_config
    overrides them at request time (infra TRD §5), and while unbound / offline
    the proxy fails closed (§6).
    """
    from configs import dify_config
    from core.agent_sdk.node.model_proxy.adapters.console_binding import (
        ConsoleBindingCache,
        ConsoleCredentialRepository,
        ConsoleRuntimeModelResolver,
    )
    from core.agent_sdk.node.model_proxy.adapters.docker_identity import DockerContainerIdentityResolver
    from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
    from core.agent_sdk.node.model_proxy.adapters.ssrf_litellm import create_ssrf_litellm_handler
    from core.agent_sdk.node.model_proxy.http_surface import create_model_proxy_app

    self_config = self_config or _create_self_config()
    if not dify_config.AGENT_NODE_CONTROL_PLANE_URL:
        raise SystemExit("AGENT_NODE_CONTROL_PLANE_URL is required for the Node model proxy")
    resolver = DockerContainerIdentityResolver(
        client=docker_client or create_docker_client(),
        network=dify_config.AGENT_NODE_MODEL_PROXY_NETWORK,
        node_id=lambda: self_config.effective_node_id,
    )
    binding_cache = ConsoleBindingCache(
        control_plane_url=dify_config.AGENT_NODE_CONTROL_PLANE_URL,
        control_token=dify_config.AGENT_NODE_CONTROL_TOKEN,
    )
    http_handler = create_ssrf_litellm_handler(platform_config_provider=lambda: self_config.platform_config)
    app = create_model_proxy_app(
        identity_resolver=resolver,
        model_resolver=ConsoleRuntimeModelResolver(binding_cache),
        credential_repository=ConsoleCredentialRepository(binding_cache),
        adapter=LiteLLMMessagesAdapter(
            first_response_timeout_seconds=lambda: _platform_value(
                self_config,
                "model_proxy_first_response_timeout_seconds",
                dify_config.AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS,
            ),
            http_handler=http_handler,
        ),
        request_body_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES,
        stream_timeout_seconds=dify_config.AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS,
        response_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES,
        stream_event_limit_bytes=dify_config.AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES,
        self_config=self_config,
    )
    app[_MODEL_IDENTITY_FORGET] = resolver.forget
    app[_MODEL_HTTP_HANDLER] = http_handler

    async def close_model_adapters(_app: web.Application) -> None:
        await http_handler.close()

    app.on_cleanup.append(close_model_adapters)
    return app


async def _serve_apps(*, control_token: str) -> None:
    from configs import dify_config

    # One holder for the whole process: registration / config-pull write it and
    # both aiohttp apps (control surface + model proxy) read it (TRD §2).
    self_config = _create_self_config()
    docker_client = create_docker_client()
    gateway_ip = ensure_internal_network(docker_client, dify_config.AGENT_NODE_MODEL_PROXY_NETWORK)
    proxy_gateway = dify_config.AGENT_NODE_MODEL_PROXY_URL or (
        f"http://{gateway_ip}:{dify_config.AGENT_NODE_MODEL_PROXY_BIND_PORT}"
    )
    proxy_app = build_model_proxy_app(docker_client=docker_client, self_config=self_config)
    identity_forget = proxy_app[_MODEL_IDENTITY_FORGET]
    proxy_runner = web.AppRunner(proxy_app)
    control_runner = web.AppRunner(
        build_node_app(
            control_token=control_token,
            docker_client=docker_client,
            model_proxy_gateway=proxy_gateway,
            identity_forget=identity_forget,
            self_config=self_config,
        )
    )
    try:
        await control_runner.setup()
        bind_host = dify_config.AGENT_NODE_MODEL_PROXY_BIND_HOST or gateway_ip
        await proxy_runner.setup()
        await web.TCPSite(proxy_runner, bind_host, dify_config.AGENT_NODE_MODEL_PROXY_BIND_PORT).start()
        await web.TCPSite(control_runner, dify_config.AGENT_NODE_BIND_HOST, dify_config.AGENT_NODE_BIND_PORT).start()
        await asyncio.Event().wait()
    finally:
        try:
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
    asyncio.run(_serve_apps(control_token=control_token))


if __name__ == "__main__":
    main()

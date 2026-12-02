"""Role-scoped control-plane HTTP surface for one Agent Node."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Any, Protocol, cast

from aiohttp import web
from aiohttp.multipart import BodyPartReader

from core.agent_sdk.adapters.console_tool_call import ToolCallRelayError
from core.agent_sdk.application.attachments.contracts import AttachmentScope, ValidatedAttachment
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.application.workspace.contracts import (
    CreateDirectoryCommand,
    DeleteDirectoryCommand,
    MoveCommand,
    RenameCommand,
    WorkspaceEntry,
    WorkspaceFile,
    WorkspacePage,
    WorkspacePath,
    WriteFileCommand,
)
from core.agent_sdk.application.workspace.errors import (
    WorkspaceDestinationExists,
    WorkspaceDirectoryNotEmpty,
    WorkspaceEntryNotFound,
    WorkspaceInvalidMove,
    WorkspaceInvalidPath,
    WorkspaceIOConflict,
    WorkspaceNotADirectory,
    WorkspaceNotAFile,
    WorkspaceOperationTooLarge,
    WorkspaceOperationUnsupported,
    WorkspaceRevisionConflict,
    WorkspaceRootOperationForbidden,
)
from core.agent_sdk.node.container_manager import RuntimeIdentityConflictError
from core.agent_sdk.node.runner_proxy import RunnerEventStream, RunnerNotReachableError, RunnerStartingError
from core.agent_sdk.node.workspace.url_import import (
    limits_from_platform_config,
    proxy_url_from_platform_config,
    run_workspace_import,
)
from core.agent_sdk.node.workspace_backup.oss import SnapshotNotFoundError
from core.agent_sdk.node.workspace_backup.restore import InvalidSnapshotKeyError, RestoreIOError
from core.agent_sdk.node.workspace_backup.scheduler import (
    BackupInProgressError,
    BackupNotAvailableError,
    RestoreInProgressError,
    WorkspaceBackupService,
)
from core.agent_sdk.node.workspace_backup.snapshot import BackupIOError, BackupTooLargeError, NothingToBackupError

logger = logging.getLogger(__name__)

_NODE_ID_KEY = web.AppKey("node_id", str)
_MANAGER_KEY = web.AppKey("container_manager", object)
_PROXY_KEY = web.AppKey("runner_proxy", object)
_FILE_STORE_FACTORY_KEY = web.AppKey("file_store_factory", object)
_ATTACHMENT_STORE_FACTORY_KEY = web.AppKey("attachment_store_factory", object)
_ATTACHMENT_STATE_STORE_KEY = web.AppKey("attachment_state_store", object)
_CONTROL_TOKEN_KEY = web.AppKey("control_token", str)
_SERVICE_STATE_KEY = web.AppKey("service_state", Callable)
_SELF_CONFIG_APPLIER_KEY = web.AppKey("self_config_applier", Callable)
# Async callback(old_node_id) fired when a self-config push switches the node's
# effective identity (bind/unbind): converges immediately (delete stale keys +
# beat under the new identity) instead of waiting for the ≤10s beat tick.
_IDENTITY_SWITCHED_HOOK_KEY = web.AppKey("identity_switched_hook", object)
_CLEANER_KEY = web.AppKey("container_cleaner", object)
_REDIS_STATE_KEY = web.AppKey("redis_state", object)
_WIPE_RUNNING_KEY = web.AppKey("wipe_running", dict)
_RUNNER_TOKENS_KEY = web.AppKey("runner_tokens", object)
_APPS_ROOT_KEY = web.AppKey("apps_root", str)
# Stores a callable returning the current limit (agent-node-logical-binding
# AC-3): handlers resolve it per request so config-pull updates apply without
# rebuilding the app.
_WORKSPACE_FILE_MAX_BYTES_KEY = web.AppKey("workspace_file_max_bytes", Callable)
_SESSION_ACTOR_KEY = web.AppKey("session_actor", object)
_SESSION_EVENT_RELAYS_KEY = web.AppKey("session_event_relays", object)
_ACTOR_TYPES = frozenset({"account", "end_user", "service_end_user"})
_ACTOR_TYPE_HEADER = "X-Dify-Actor-Type"
_ACTOR_ID_HEADER = "X-Dify-Actor-Id"
_TOOL_CALLER_KEY = web.AppKey("tool_caller", object)
_WORKSPACE_IMPORT_KEY = web.AppKey("workspace_import_runner", Callable)
_WORKSPACE_GIT_KEY = web.AppKey("workspace_git_runner", Callable)
_WORKSPACE_IMPORT_WORKERS = 2
_WORKSPACE_BACKUP_SERVICE_KEY = web.AppKey("workspace_backup_service", object)
_RECREATE_DRAIN_TIMEOUT_SECONDS = 5.0
# CR F3: static transport ceiling. The dynamic workspace limit lives in per-request
# handler checks (callable getter, refreshed by config-pull) — client_max_size must
# NOT be derived from the startup value of that limit, or increasing it later would
# silently 413 until node restart. This ceiling only bounds raw body bytes.
_REQUEST_BODY_HARD_LIMIT_BYTES = 256 * 1024 * 1024
_UPLOAD_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")


class _ContainerManagerLike(Protocol):
    async def ensure(
        self,
        key: RuntimeInstanceKey,
        instance_id: str,
        node_id: str,
        data_path: str,
        generation: int,
        runtime_env: dict[str, Any] | None = None,
    ) -> Any: ...
    async def destroy(
        self,
        key: RuntimeInstanceKey,
        *,
        instance_id: str | None = None,
        generation: int | None = None,
    ) -> str | None: ...
    async def data_path(self, key: RuntimeInstanceKey, *, instance_id: str, generation: int) -> str | None: ...
    async def self_check(self, key: RuntimeInstanceKey) -> Any: ...
    async def stop(self, key: RuntimeInstanceKey) -> None: ...


class _RunnerProxyLike(Protocol):
    async def open_run(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> RunnerEventStream: ...
    async def open_events(self, key: RuntimeInstanceKey, session_id: str) -> RunnerEventStream: ...
    async def open_app_events(self, key: RuntimeInstanceKey) -> RunnerEventStream: ...
    async def inject_message(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def stop(
        self, key: RuntimeInstanceKey, session_id: str, *, run_id: str | None = None, client_message_id: str
    ) -> dict[str, Any]: ...
    async def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> Any: ...
    async def set_permission_mode(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def set_model(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def drain(self, key: RuntimeInstanceKey, timeout: float) -> dict[str, Any]: ...
    async def list_sessions(self, key: RuntimeInstanceKey) -> Any: ...
    async def get_messages(self, key: RuntimeInstanceKey, session_id: str) -> Any: ...
    async def get_attachment_content(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        download: bool,
    ) -> tuple[bytes, dict[str, str]]: ...
    async def delete_session(self, key: RuntimeInstanceKey, session_id: str) -> Any: ...
    async def delete_many(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any: ...
    async def run_statuses(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any: ...


class _ContainerCleaner(Protocol):
    async def remove_labelled(self) -> list[str]: ...


class _ToolCallerLike(Protocol):
    """Phase 3.2 console relay for container tool calls and session-open warmup."""

    async def execute(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]: ...
    async def execute_event_report(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]: ...
    async def trigger_embedding_warmup(self, app_id: str) -> None: ...


class _AttachmentStoreLike(Protocol):
    def __enter__(self) -> _AttachmentStoreLike: ...
    def __exit__(self, *_args: object) -> None: ...
    def save(
        self,
        *,
        scope: AttachmentScope,
        upload_id: str,
        original_name: str,
        declared_media_type: str,
        chunks: Iterable[bytes],
    ) -> ValidatedAttachment: ...
    def read(self, attachment: ValidatedAttachment) -> bytes: ...
    def delete(self, attachment: ValidatedAttachment) -> None: ...


class _AttachmentClaimLike(Protocol):
    claim_id: str
    attachments: tuple[ValidatedAttachment, ...]


class _AttachmentStateStoreLike(Protocol):
    def create_upload(self, scope: AttachmentScope, upload_id: str) -> None: ...
    def mark_ready(self, attachment: ValidatedAttachment) -> None: ...
    def claim(self, scope: AttachmentScope, upload_ids: list[str], client_message_id: str) -> _AttachmentClaimLike: ...
    def rollback(self, scope: AttachmentScope, upload_ids: Sequence[str], claim_id: str) -> None: ...
    def consume(self, scope: AttachmentScope, upload_ids: Sequence[str], claim_id: str) -> None: ...


_FileStoreFactory = Callable[[RuntimeInstanceKey, str | None], Any]
_AttachmentStoreFactory = Callable[[RuntimeInstanceKey, str, AttachmentScope], _AttachmentStoreLike]


def _manager(app: web.Application) -> _ContainerManagerLike:
    return cast(_ContainerManagerLike, app[_MANAGER_KEY])


def _proxy(app: web.Application) -> _RunnerProxyLike:
    return cast(_RunnerProxyLike, app[_PROXY_KEY])


def _attachment_state_store(app: web.Application) -> _AttachmentStateStoreLike | None:
    return cast(_AttachmentStateStoreLike | None, app.get(_ATTACHMENT_STATE_STORE_KEY))


def _container_gone_response() -> web.Response:
    return web.json_response({"code": "runner_container_gone"}, status=409)


def _runner_starting_response() -> web.Response:
    return web.json_response({"code": "runner_starting"}, status=409)


def _runner_tokens(app: web.Application) -> Any:
    return cast(Any, app[_RUNNER_TOKENS_KEY])


def _runner_token_path(path: str) -> bool:
    """Only the container→Node outbound internal paths use runner-token auth."""
    return (
        path.endswith("/internal/completions")
        or path.endswith("/internal/tool-call")
        or path.endswith("/internal/event-report")
    )


def _is_maintenance_allowed_path(path: str) -> bool:
    """Paths that must stay reachable while the node is offline (maintenance mode).

    - ``/health``: liveness probe for the ops plane.
    - workspace-backup: snapshot/restore are the point of taking the node offline.
    - ``/instances/stop``: the offline fan-out's own teardown channel.
    - ``/nodes/wipe-apps-content``: unbound-node leftover wipe (console-gated).
    """
    if path == "/health":
        return True
    if path.endswith("/instances/stop"):
        return True
    if path.endswith("/self-config"):
        return True
    if path == "/nodes/wipe-apps-content":
        return True
    return "/workspace-backup/" in path


@web.middleware
async def _require_serving_state(request: web.Request, handler):
    """Offline-side AOP 拦截 (A 方案): the node only serves while service_state is serving.

    Config-pull keeps ``self_config.service_state`` current, so a node flipped
    offline starts refusing every user/runtime path here — with one stable code
    (``node_maintenance``) so chat/file surfaces all show the same banner.
    """
    get_service_state = request.app[_SERVICE_STATE_KEY]
    if get_service_state() != "serving" and not _is_maintenance_allowed_path(request.path):
        raise web.HTTPConflict(text=json.dumps({"code": "node_maintenance"}), content_type="application/json")
    return await handler(request)


@web.middleware
async def _normalize_oversize_body(request: web.Request, handler):
    """Normalize transport-level 413s to the JSON error contract (CR F3).

    Handlers raise ``HTTPRequestEntityTooLarge`` themselves with a JSON body
    (``{"code": "workspace_file_too_large"}``); aiohttp's own ``client_max_size``
    check raises the same class with a plain default body before any handler runs.
    Normalize only the non-JSON case so the handler contract always holds.
    """
    try:
        return await handler(request)
    except web.HTTPRequestEntityTooLarge as error:
        text = error.text or ""
        is_json_contract = text.lstrip().startswith("{")
        if is_json_contract:
            raise
        raise web.HTTPRequestEntityTooLarge(
            max_size=_REQUEST_BODY_HARD_LIMIT_BYTES,
            actual_size=None,
            text=json.dumps({"code": "request_body_too_large"}),
            content_type="application/json",
        ) from error


@web.middleware
async def _authenticate_runner_outbound(request: web.Request, handler):
    """Verify the per-instance RunNet token before the two outbound internal paths parse owner data.

    Reuses the RunnerTokenStore (A1/B2, see the callback-token ADR): the container's
    outbound token is the same ``AGENT_RUNNER_TOKEN`` injected into its env. The Node
    asserts that token belongs to this ``instance_id``/``generation`` by asking the
    same store it already uses to verify Node→container calls, so no third value
    exists and no separate revocation is needed.
    """
    if not _runner_token_path(request.path):
        return await handler(request)
    body = await request.json()
    instance_id, generation = body.get("instance_id"), body.get("generation")
    if not isinstance(instance_id, str) or not isinstance(generation, int):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_runner_identity"}), content_type="application/json")
    key = _key(request)
    try:
        expected = f"Bearer {_runner_tokens(request.app).get(key, instance_id, generation)}"
    except RuntimeError:
        raise web.HTTPConflict(
            text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json"
        ) from None
    provided = request.headers.get("Authorization", "")
    if not compare_digest(provided.encode(), expected.encode()):
        raise web.HTTPUnauthorized(
            text=json.dumps({"code": "unauthorized"}),
            content_type="application/json",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await handler(request)


@web.middleware
async def _authenticate_control_plane(request: web.Request, handler):
    """Authenticate before route handlers parse tenant-owned resource identifiers.

    Health is public; the two internal outbound paths defer to the runner-token
    middleware instead of the deployment-level control token.
    """
    if request.path == "/health" or _runner_token_path(request.path):
        return await handler(request)
    provided = request.headers.get("Authorization", "")
    expected = f"Bearer {request.app[_CONTROL_TOKEN_KEY]}"
    if not compare_digest(provided.encode(), expected.encode()):
        raise web.HTTPUnauthorized(
            text=json.dumps({"code": "unauthorized"}),
            content_type="application/json",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return await handler(request)


async def _health(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


def _key(request: web.Request) -> RuntimeInstanceKey:
    try:
        role = RuntimeRole(request.match_info["runtime_role"])
    except ValueError as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_runtime_role"}), content_type="application/json"
        ) from error
    return RuntimeInstanceKey(app_id=request.match_info["app_id"], role=role)


_ALLOWED_RUNTIME_ENV = frozenset({"AGENT_RUNNER_MODEL", "AGENT_RUNNER_LAUNCH_CONFIG"})


def _is_forbidden_runtime_env(name: str) -> bool:
    normalized = name.upper()
    if name in _ALLOWED_RUNTIME_ENV:
        return False
    return normalized not in _ALLOWED_RUNTIME_ENV


async def _lifecycle_body(request: web.Request) -> tuple[str, int, dict[str, str] | None]:
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError) as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json"
        ) from error
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("instance_id"), str)
        or not isinstance(body.get("generation"), int)
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    runtime_env = body.get("runtime_env")
    if runtime_env is not None and (
        not isinstance(runtime_env, dict)
        or not all(isinstance(key, str) and isinstance(value, str) for key, value in runtime_env.items())
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    normalized_env = dict(runtime_env) if runtime_env else None
    if normalized_env and any(_is_forbidden_runtime_env(name) for name in normalized_env):
        raise web.HTTPBadRequest(text=json.dumps({"code": "forbidden_runtime_env"}), content_type="application/json")
    return body["instance_id"], body["generation"], normalized_env


def _derived_data_path(request: web.Request, key: RuntimeInstanceKey) -> str:
    """The node owns its data layout: derive the role's path from its own apps_root.

    The worker no longer sends ``local_data_path`` — the node lays out
    ``{apps_root}/{runtime_role}/{app_id}`` itself, so a root/role skew between
    console and node can never produce a containment rejection. The value is
    passed to the container runtime as the bind-mount source and recorded by the
    container index, which later resolve paths for runtime/file routes.

    ``app_id`` is an untrusted URL path segment, so it is validated as a safe leaf
    name before joining: ``.``/``..``/separators are rejected, and the real path
    must stay under apps_root. Otherwise a crafted id could make ensure mount, and
    a later destroy ``rmtree``, a path above the app dir (regression vs. the old
    ``_trusted_data_path`` containment).
    """
    if key.app_id in {"", ".", ".."} or "/" in key.app_id or "\\" in key.app_id:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_data_path"}), content_type="application/json")
    root = Path(os.path.realpath(request.app[_APPS_ROOT_KEY]))
    candidate = Path(os.path.realpath(root / key.role.value / key.app_id))
    if candidate != root and root not in candidate.parents:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_data_path"}), content_type="application/json")
    return str(candidate)


async def _ensure(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, runtime_env = await _lifecycle_body(request)
    data_path = _derived_data_path(request, key)
    manager = _manager(request.app)
    try:
        await manager.ensure(
            key,
            instance_id,
            request.app[_NODE_ID_KEY],
            data_path,
            generation,
            runtime_env=runtime_env,
        )
    except RuntimeIdentityConflictError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "runtime_identity_conflict"}), content_type="application/json"
        ) from error
    return web.json_response({"ensured": True})


async def _self_config(request: web.Request) -> web.Response:
    """Full self-config push (A 方案下发, 取代周期 config-pull)。

    Console 在每次 self-config 变更后推完整快照; 节点原子 apply 到 holder。body:
    ``{bound, logical_node_id, service_state, platform_config}``。
    """
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        body = None
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_self_config"}), content_type="application/json")
    old_node_id = request.app[_SELF_CONFIG_APPLIER_KEY](
        bool(body.get("bound", False)),
        body.get("logical_node_id") or None,
        body.get("service_state") or None,
        body.get("platform_config") or None,
    )
    # 身份切换(绑定/解绑)时 applier 返回旧 effective_node_id: 立即收敛到新身份,
    # 不等 ≤10s 的下一个 beat tick —— 解绑后真实节点立刻回到资源池, 绑定后逻辑
    # 节点立刻出现。hook 缺失(测试/非心跳场景)时降级为仅应用配置。
    if old_node_id is not None:
        hook = request.app.get(_IDENTITY_SWITCHED_HOOK_KEY)
        if hook is not None:
            await hook(old_node_id)
    return web.json_response({"applied": True})


async def _instance_stop(request: web.Request) -> web.Response:
    """Instance-level stop (A 方案下线真停): tear down the container, keep the data dirs.

    Unlike ``/destroy`` (which also rmtrees ``local_data_path``), ``stop`` only
    removes the running container so the node can flip to a truly-cold maintenance
    state while its workspaces stay restorable/rebuildable on next ensure. Idempotent.
    """
    key = _key(request)
    manager = _manager(request.app)
    await manager.stop(key)
    return web.json_response({"stopped": True})


async def _destroy(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, _ = await _lifecycle_body(request)
    manager = _manager(request.app)
    try:
        trusted_data_path = await manager.destroy(
            key,
            instance_id=instance_id,
            generation=generation,
        )
    except RuntimeIdentityConflictError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "runtime_identity_conflict"}), content_type="application/json"
        ) from error
    if trusted_data_path is None:
        # 容器已不在(闲置已停 / 节点重启后索引漂移), 但本节点数据目录布局是确定性的
        # ({apps_root}/{role}/{app_id})。删除方(控制面)是权威, 兜底按推导路径 rmtree,
        # 而不是返回 stale_runtime_instance——否则控制面会当成"已不在节点"跳过清理,
        # 目录变成孤儿并被周期备份当成存活应用反复快照。
        trusted_data_path = _derived_data_path(request, key)
    try:
        shutil.rmtree(trusted_data_path, ignore_errors=True)
    except Exception:
        logger.warning("Failed to remove local dir for %s/%s", key.app_id, key.role.value, exc_info=True)
    return web.json_response({"destroyed": True})


_WIPE_ROLE_DIRS = ("preview", "published")


def _list_app_dirs(apps_root: str) -> list[Path]:
    """Snapshot every removable app directory under {apps_root}/{preview,published}."""
    dirs: list[Path] = []
    for role in _WIPE_ROLE_DIRS:
        role_dir = Path(apps_root) / role
        if not role_dir.is_dir():
            continue
        for child in role_dir.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                dirs.append(child)
    return dirs


async def _run_wipe_apps_content(app: web.Application, total_dirs: list[Path]) -> None:
    """Background wipe: stop labeled containers, rmtree each app dir one by one, and
    mirror progress into Redis (``agent:node:wipe:{node_id}``) which the console reads
    to gate bind / report status. Deletes the Redis marker on completion (per user's
    choice) so bind lifts immediately; a crashed process lets the key's TTL lift it.
    Never blocks the aiohttp loop — every rmtree runs in a worker thread.
    """
    redis_state = app[_REDIS_STATE_KEY]
    node_id = app[_NODE_ID_KEY]
    cleaner = app[_CLEANER_KEY]
    error_code: str | None = None

    async def report(removed_dirs: int, removed_containers: int) -> None:
        if redis_state is None:
            return
        try:
            await redis_state.set_node_wipe_status(
                node_id,
                {"removed_dirs": removed_dirs, "total_dirs": len(total_dirs), "removed_containers": removed_containers},
            )
        except Exception:
            logger.warning("wipe-apps-content: status write failed", exc_info=True)

    try:
        removed_containers = 0
        if cleaner is not None:
            try:
                removed_containers = len(await cleaner.remove_labelled())
            except Exception:
                logger.warning("wipe-apps-content: container cleanup failed", exc_info=True)
            await report(0, removed_containers)
        removed_dirs = 0
        for child in total_dirs:
            try:
                await asyncio.to_thread(shutil.rmtree, child, True)
            except Exception:
                logger.warning("wipe-apps-content: rmtree failed for %s", child, exc_info=True)
            removed_dirs += 1
            await report(removed_dirs, removed_containers)
    except Exception as error:  # deliberately narrow-to-keep-running semantics are via per-item try
        error_code = f"{type(error).__name__}"
        logger.warning("wipe-apps-content: wipe aborted: %s", error, exc_info=True)
    finally:
        if error_code is not None:
            logger.warning("wipe-apps-content: wipe errored node=%s error=%s", node_id, error_code)
        if redis_state is not None:
            try:
                await redis_state.clear_node_wipe_status(node_id)
            except Exception:
                logger.warning("wipe-apps-content: status clear failed", exc_info=True)
        app[_WIPE_RUNNING_KEY]["running"] = False
        app[_WIPE_RUNNING_KEY]["error"] = error_code
        logger.info("wipe-apps-content: finished node=%s dirs=%d error=%s", node_id, len(total_dirs), error_code)


async def _wipe_apps_content(request: web.Request) -> web.Response:
    """Start an asynchronous wipe of ALL app content on this node.

    Console-gated node-local resource cleanup for the unbound physical node pool. Cleans
    containers + {apps_root}/{preview,published}/* in a background task; progress is
    mirrored into Redis so the console gates bind + reports status. Returns immediately
    (202) — never blocks on a large rmtree. Idempotent: a wipe already running 409s.
    """
    tracking = request.app[_WIPE_RUNNING_KEY]
    if tracking.get("running"):
        raise web.HTTPConflict(text=json.dumps({"code": "wipe_in_progress"}), content_type="application/json")
    total_dirs = _list_app_dirs(request.app[_APPS_ROOT_KEY])
    tracking["running"] = True
    tracking["error"] = None
    # 先把初始状态写进 Redis, 否则控制面首个 poll 会在任务真正写到之前读空竞态漏算 running 状态。
    redis_state = request.app[_REDIS_STATE_KEY]
    if redis_state is not None:
        try:
            await redis_state.set_node_wipe_status(
                request.app[_NODE_ID_KEY],
                {"removed_dirs": 0, "total_dirs": len(total_dirs), "removed_containers": 0},
            )
        except Exception:
            logger.warning("wipe-apps-content: initial status write failed", exc_info=True)
    tracking["task"] = asyncio.create_task(_run_wipe_apps_content(request.app, total_dirs))
    return web.json_response({"started": True, "total_dirs": len(total_dirs)}, status=202)


async def _recreate(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, _ = await _lifecycle_body(request)
    manager = _manager(request.app)
    proxy = _proxy(request.app)
    try:
        await proxy.drain(key, _RECREATE_DRAIN_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("Drain before recreate failed for %s/%s", key.app_id, key.role.value, exc_info=True)
    trusted_data_path = await manager.destroy(key, instance_id=instance_id, generation=generation)
    if trusted_data_path is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    return web.json_response({"destroyed": True})


async def _messages(request: web.Request) -> web.Response:
    """Fence the instance, atomically claim uploads, and send only trusted metadata."""
    from core.agent_sdk.application.attachments.contracts import AttachmentScope

    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    data_path = await _runtime_data_path(request, key, body=body)
    tenant_id = body.get("tenant_id")
    upload_ids = body.get("upload_ids", [])
    client_message_id = body.get("client_message_id")
    try:
        from uuid import UUID

        client_message_uuid = UUID(client_message_id, version=4) if isinstance(client_message_id, str) else None
        valid_client_message_id = (
            client_message_uuid is not None
            and client_message_uuid.version == 4
            and isinstance(client_message_id, str)
            and str(client_message_uuid) == client_message_id.lower()
        )
    except ValueError:
        valid_client_message_id = False
    if not isinstance(tenant_id, str) or not valid_client_message_id or not isinstance(upload_ids, list):
        raise web.HTTPUnprocessableEntity(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    if (
        len(upload_ids) > 5
        or len(upload_ids) != len(set(upload_ids))
        or not all(isinstance(item, str) and _UPLOAD_ID_PATTERN.fullmatch(item) for item in upload_ids)
    ):
        raise web.HTTPUnprocessableEntity(
            text=json.dumps({"code": "attachment_limit_exceeded"}), content_type="application/json"
        )

    scope = AttachmentScope(tenant_id=tenant_id, app_id=key.app_id, runtime_role=key.role)
    state_store = _attachment_state_store(request.app)
    store_factory = cast(_AttachmentStoreFactory | None, request.app.get(_ATTACHMENT_STORE_FACTORY_KEY))
    claim = None
    attachments: list[dict[str, Any]] = []
    if upload_ids:
        if state_store is None or store_factory is None:
            raise web.HTTPServiceUnavailable(
                text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
            )
        from core.agent_sdk.application.attachments.errors import (
            AttachmentLimitExceeded,
            AttachmentStateUnavailable,
            AttachmentUploadNotFound,
            AttachmentUploadNotReady,
        )

        try:
            claim = await asyncio.to_thread(state_store.claim, scope, upload_ids, client_message_id)
        except AttachmentUploadNotFound as error:
            raise web.HTTPNotFound(
                text=json.dumps({"code": "upload_not_found"}), content_type="application/json"
            ) from error
        except AttachmentUploadNotReady as error:
            raise web.HTTPConflict(
                text=json.dumps({"code": "upload_not_ready"}), content_type="application/json"
            ) from error
        except AttachmentLimitExceeded as error:
            raise web.HTTPUnprocessableEntity(
                text=json.dumps({"code": "attachment_limit_exceeded"}), content_type="application/json"
            ) from error
        except AttachmentStateUnavailable as error:
            raise web.HTTPServiceUnavailable(
                text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
            ) from error
        attachments = [
            {
                "upload_id": item.upload_id,
                "relative_path": item.relative_path,
                "original_name": item.original_name,
                "kind": item.kind.value,
                "media_type": item.media_type,
                "size": item.size,
                "sha256": item.sha256,
                "width": item.width,
                "height": item.height,
            }
            for item in claim.attachments
        ]
    runner_body = {
        "client_message_id": client_message_id,
        "text": body.get("text", ""),
        "session_key": body.get("session_key"),
        "attachments": attachments,
        "claim_id": claim.claim_id if claim else None,
    }
    _record_session_actor(request.app, key, session_id, body)
    try:
        result = await _proxy(request.app).inject_message(key, session_id, runner_body)
    except RunnerStartingError:
        if claim is not None:
            await asyncio.to_thread(state_store.rollback, scope, upload_ids, claim.claim_id)
        return _runner_starting_response()
    except Exception:
        if claim is not None:
            await asyncio.to_thread(state_store.rollback, scope, upload_ids, claim.claim_id)
        raise
    return web.json_response(result)


async def _completion(request: web.Request) -> web.Response:
    """Finalize an attachment claim after the shared Node middleware authenticates it."""
    from core.agent_sdk.application.attachments.contracts import AttachmentScope
    from core.agent_sdk.application.attachments.errors import AttachmentUploadNotFound, AttachmentUploadNotReady

    key = _key(request)
    body = await request.json()
    instance_id, generation = body.get("instance_id"), body.get("generation")
    tenant_id, claim_id, upload_ids, outcome = (
        body.get("tenant_id"),
        body.get("claim_id"),
        body.get("upload_ids"),
        body.get("outcome"),
    )
    if (
        not isinstance(instance_id, str)
        or not isinstance(generation, int)
        or not isinstance(tenant_id, str)
        or not isinstance(claim_id, str)
        or not isinstance(upload_ids, list)
        or not upload_ids
        or any(not isinstance(upload_id, str) or not upload_id for upload_id in upload_ids)
        or outcome not in {"committed", "failed"}
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_completion"}), content_type="application/json")
    manager = _manager(request.app)
    if await manager.data_path(key, instance_id=instance_id, generation=generation) is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    state_store = _attachment_state_store(request.app)
    if state_store is None:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
        )
    scope = AttachmentScope(tenant_id=tenant_id, app_id=key.app_id, runtime_role=key.role)
    operation = state_store.consume if outcome == "committed" else state_store.rollback
    try:
        await asyncio.to_thread(operation, scope, upload_ids, claim_id)
    except (AttachmentUploadNotFound, AttachmentUploadNotReady) as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "attachment_claim_mismatch"}), content_type="application/json"
        ) from error
    return web.json_response({"completed": True})


def _record_session_actor(app: web.Application, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> None:
    """Record the requesting actor for a session from a trusted message/run body.

    The actor comes from the control plane (already authenticated at the boundary),
    never from the container. Store keyed by ``(app_id, role, session_id)`` so
    distinct apps/roles sharing a session id never cross-read. A body without both
    actor fields is a no-op (legacy message path), leaving any prior actor intact.
    """
    actor_type = body.get("actor_type")
    actor_id = body.get("actor_id")
    if not isinstance(actor_type, str) or not isinstance(actor_id, str) or not actor_id:
        logger.warning(
            "record_session_actor no-op: session=%s key=%s/%s actor_type=%r actor_id=%r",
            session_id,
            key.app_id,
            key.role.value,
            actor_type,
            actor_id,
        )
        return
    store = app.get(_SESSION_ACTOR_KEY)
    if store is None:
        logger.warning("record_session_actor: no actor store in app")
        return
    store[(key.app_id, key.role.value, session_id)] = (actor_type, actor_id)
    logger.info(
        "record_session_actor: stored session=%s key=%s/%s actor=%s/%s",
        session_id,
        key.app_id,
        key.role.value,
        actor_type,
        actor_id,
    )


def _event_actor_key(key: RuntimeInstanceKey, session_id: str) -> tuple[str, str, str]:
    return (key.app_id, key.role.value, session_id)


def _acquire_event_actor(
    app: web.Application,
    key: RuntimeInstanceKey,
    session_id: str,
    actor_type: str | None,
    actor_id: str | None,
) -> None:
    """Count this events relay, and record the actor only when it is the first.

    A live relay means the Runner session is still subscribed, so a later opener
    must not replace the actor mid-turn. When the count is zero the previous
    session may already have been reaped; this open becomes the actor. The
    check and the increment happen before the first await, so the event loop
    cannot interleave another ``_events`` between them.
    """
    relays: dict[tuple[str, str, str], int] = app[_SESSION_EVENT_RELAYS_KEY]
    map_key = _event_actor_key(key, session_id)
    if relays.get(map_key, 0) == 0 and actor_type in _ACTOR_TYPES and isinstance(actor_id, str) and actor_id:
        store = app.get(_SESSION_ACTOR_KEY)
        if store is not None:
            store[map_key] = (actor_type, actor_id)
            logger.info(
                "record_session_actor: stored session=%s key=%s/%s actor=%s/%s",
                session_id,
                key.app_id,
                key.role.value,
                actor_type,
                actor_id,
            )
    relays[map_key] = relays.get(map_key, 0) + 1


def _release_event_relay(app: web.Application, key: RuntimeInstanceKey, session_id: str) -> None:
    """Drop one events relay. A failed open must release too, or the slot stays taken."""
    relays: dict[tuple[str, str, str], int] | None = app.get(_SESSION_EVENT_RELAYS_KEY)
    if relays is None:
        return
    map_key = _event_actor_key(key, session_id)
    remaining = relays.get(map_key, 0) - 1
    if remaining <= 0:
        relays.pop(map_key, None)
    else:
        relays[map_key] = remaining


def _session_actor(app: web.Application, key: RuntimeInstanceKey, session_id: str) -> tuple[str, str] | None:
    """Look up the recorded actor for a session (search / eager attribution)."""
    store = app.get(_SESSION_ACTOR_KEY)
    if store is None:
        return None
    return store.get((key.app_id, key.role.value, session_id))


async def _tool_call(request: web.Request) -> web.StreamResponse:
    """Relay one container tool call to the console (agent-node-db-decouple Phase 3.2).

    The Node keeps no DB credentials: tenant re-derivation, ``ToolManager``
    resolution, login-forward context attachment, and knowledge retrieval all
    execute console-side behind ``POST /console/api/agent-nodes/tool-calls``.
    The Node only attaches the trusted session actor recorded at message/run
    entry, forwards the descriptor + call args, and relays the response —
    console error codes reach the container with their status unchanged, and a
    relay outage degrades to a bounded ``is_error`` tool result.
    """
    key = _key(request)
    body = await request.json()
    provider_type = body.get("provider_type")
    provider_id = body.get("provider_id")
    tool_name = body.get("tool_name")
    tool_parameters = body.get("tool_parameters")
    if not all(isinstance(value, str) and value for value in (provider_type, provider_id, tool_name)) or not isinstance(
        tool_parameters, dict
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_tool_call"}), content_type="application/json")

    client = cast(_ToolCallerLike | None, request.app.get(_TOOL_CALLER_KEY))
    if client is None:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "tool_call_unavailable"}), content_type="application/json"
        )

    session_id = body.get("session_id")
    actor = _session_actor(request.app, key, session_id) if isinstance(session_id, str) else None
    payload: dict[str, Any] = {
        "app_id": key.app_id,
        "runtime_role": key.role.value,
        "provider_type": provider_type,
        "provider_id": provider_id,
        "tool_name": tool_name,
        "credential_ref_id": body.get("credential_ref_id"),
        "tool_parameters": tool_parameters,
        "sets": body.get("sets"),
        "session_id": session_id,
        "conversation_key": body.get("conversation_key"),
        "instance_id": body.get("instance_id"),
        "generation": body.get("generation"),
        "tool_use_id": body.get("tool_use_id"),
    }
    if actor is not None:
        payload["actor_type"], payload["actor_id"] = actor

    try:
        status, relayed = await client.execute(payload)
    except ToolCallRelayError as error:
        logger.warning("tool-call relay failed (%s/%s/%s): %s", provider_type, provider_id, tool_name, error)
        return web.json_response(
            {"content": [{"type": "text", "text": f"tool execution failed: {error}"}], "is_error": True}
        )
    if (
        status == 200
        and body.get("tool_use_id")
        and isinstance(relayed, dict)
        and ("workspace_download" in relayed or "workspace_git" in relayed)
    ):
        return await _workspace_download_response(request, key, body, relayed, tool_parameters)
    if status == 200:
        return web.json_response(relayed)
    error = relayed.get("error")
    code = error.get("type") if isinstance(error, dict) else None
    return web.json_response({"code": code or "tool_call_failed"}, status=status)


async def _workspace_download_response(
    request: web.Request,
    key: RuntimeInstanceKey,
    body: dict[str, Any],
    relayed: dict[str, Any],
    tool_parameters: dict[str, Any],
) -> web.StreamResponse:
    """Stream one workspace operation and exactly one terminal tool result."""
    # Fence the runtime before prepare(): once an NDJSON 200 is committed, a
    # stale-instance 409 can no longer replace it and would be swallowed into an
    # in-band import failure instead of reaching the control plane unchanged.
    data_path = await _runtime_data_path(request, key, body=body)
    progress: AsyncIterator[dict[str, Any]] | None = None
    response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await response.prepare(request)
    try:
        is_git = "workspace_git" in relayed
        instruction = relayed.get("workspace_git" if is_git else "workspace_download")
        parameters = instruction if isinstance(instruction, dict) else tool_parameters
        runner_key = _WORKSPACE_GIT_KEY if is_git else _WORKSPACE_IMPORT_KEY
        progress = cast(Callable[..., Any], request.app[runner_key])(
            data_path=data_path,
            tool_use_id=body["tool_use_id"],
            parameters=parameters,
            app_id=key.app_id,
            runtime_role=key.role.value,
            serving=request.app[_SERVICE_STATE_KEY]() == "serving",
        )
        async for frame in progress:
            if not isinstance(frame, dict) or frame.get("type") not in {"progress", "result"}:
                continue
            await response.write(json.dumps(frame).encode() + b"\n")
    except asyncio.CancelledError:
        raise
    except Exception as error:
        # Git credentials may occur in arbitrary upstream exceptions. Never log
        # exception text or traceback from this secret-bearing operation boundary.
        logger.info("workspace operation failed (%s)", type(error).__name__)
        result = {
            "type": "result",
            "content": [{"type": "text", "text": "导入未完成"}],
            "is_error": True,
        }
        try:
            await response.write(json.dumps(result).encode() + b"\n")
        except Exception:
            logger.debug("Workspace import result write failed after client disconnect", exc_info=True)
    finally:
        if progress is not None:
            aclose = getattr(progress, "aclose", None)
            if aclose is not None:
                await aclose()
    return response


async def _run_end_title(request: web.Request, session_id: str) -> str | None:
    """Best-effort SDK display title for the T2 ``auto_title`` projection.

    Every uplink reaching the report handler is a run END (the emitter only
    reports ``is_end=True``), by which point Claude Code has generated the
    session summary. The summary lives in the Runner's transcript, read back
    through its session list (``title`` is ``custom_title or summary``). Any
    failure — runner unreachable, proxy error, session gone — degrades to
    relaying without the title: the unread mark on this same uplink is
    authoritative, and the title catches up on the next run end.
    """
    try:
        key = _key(request)
        rows = await _proxy(request.app).list_sessions(key)
    except Exception:  # fail-soft: the relay must never be blocked by a title read
        logger.debug("event-report title read failed sid=%s", session_id, exc_info=True)
        return None
    if not isinstance(rows, list):
        return None
    for row in rows:
        if not isinstance(row, dict) or row.get("session_id") != session_id:
            continue
        title = row.get("title")
        return title.strip() or None if isinstance(title, str) else None
    return None


async def _event_report(request: web.Request) -> web.Response:
    """Relay one App runtime event to the console (T2 uplink, 阶段 D).

    The Node keeps no DB credentials and no retry: the Runner's reporter owns
    retries (contract §4.6). The Node only re-validates the envelope (contract
    §6), strips the runner-identity fields it already consumed for auth, forwards
    the envelope to ``POST /console/api/agent-nodes/event-report``, and relays
    the console's status + error code verbatim (no swallow, no retry).
    """
    body = await request.json()
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    event_type = body.get("type")
    app_id = body.get("app_id")
    role = body.get("role")
    session_id = body.get("session_id")
    tenant_id = body.get("tenant_id")
    if body.get("v") != 1 or not isinstance(event_type, str) or not event_type:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    if not isinstance(app_id, str) or not app_id or len(app_id) > 255:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    if role not in {"preview", "published"}:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    if not isinstance(session_id, str) or not session_id:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    if tenant_id is not None and not isinstance(tenant_id, str):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_event_report"}), content_type="application/json")
    if tenant_id == "":
        # Degenerate "absent" — normalize to None so the console resolves the tenant.
        tenant_id = None

    client = cast(_ToolCallerLike | None, request.app.get(_TOOL_CALLER_KEY))
    if client is None:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "event_report_unavailable"}), content_type="application/json"
        )

    payload: dict[str, Any] = {
        "v": body["v"],
        "type": event_type,
        "app_id": app_id,
        "tenant_id": tenant_id,
        "role": role,
        "session_id": session_id,
        "seq": body.get("seq"),
        "ts": body.get("ts"),
    }
    # Ride-along title projection (标题同步 via 总线): the runner envelope stays
    # stateless (D3); the Node, which can reach the transcript, attaches the
    # current SDK display title for the console to land next to the unread mark.
    auto_title = await _run_end_title(request, session_id)
    if auto_title is not None:
        payload["auto_title"] = auto_title
    try:
        status, relayed = await client.execute_event_report(payload)
    except ToolCallRelayError as error:
        logger.warning("event-report relay failed (%s/%s/%s): %s", app_id, role, session_id, error)
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "event_report_unavailable"}), content_type="application/json"
        ) from error
    if status == 200:
        return web.json_response(relayed)
    error = relayed.get("error")
    code = error.get("type") if isinstance(error, dict) else None
    return web.json_response({"code": code or "event_report_failed"}, status=status)


async def _runs(request: web.Request) -> web.StreamResponse:
    """Eagerly open and relay one finite Runner Run stream."""
    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    _record_session_actor(request.app, key, session_id, body)
    try:
        stream = await _proxy(request.app).open_run(key, session_id, body)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except Exception as error:
        import aiohttp

        if isinstance(error, aiohttp.ClientResponseError) and error.status == 409:
            return web.json_response({"code": "session_busy"}, status=409)
        raise
    headers = {"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    if stream.run_id is not None:
        headers["X-Run-ID"] = stream.run_id
    response = web.StreamResponse(status=200, headers=headers)
    try:
        await response.prepare(request)
        async for chunk in stream:
            await response.write(chunk)
        await response.write_eof()
    finally:
        await stream.close()
    return response


async def _events(request: web.Request) -> web.StreamResponse:
    key, session_id = _key(request), request.match_info["session_id"]
    _acquire_event_actor(
        request.app,
        key,
        session_id,
        request.headers.get(_ACTOR_TYPE_HEADER),
        request.headers.get(_ACTOR_ID_HEADER),
    )
    try:
        try:
            # Fixed user_query prompts are embedded before the Runner's eager
            # budget starts, so the retrieval call reads Redis. The warmup runs
            # console-side (Phase 3.2: the Node holds no DB credentials); the
            # await preserves the "warmed before stream open" ordering while
            # staying best-effort — a console outage must not block events.
            tool_caller = cast(_ToolCallerLike | None, request.app.get(_TOOL_CALLER_KEY))
            if tool_caller is not None:
                await tool_caller.trigger_embedding_warmup(key.app_id)
            stream = await _proxy(request.app).open_events(key, session_id)
        except RunnerStartingError:
            return _runner_starting_response()
        except RunnerNotReachableError:
            return _container_gone_response()
        response = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        try:
            await response.prepare(request)
            async for chunk in stream:
                await response.write(chunk)
            await response.write_eof()
        finally:
            await stream.close()
        return response
    finally:
        _release_event_relay(request.app, key, session_id)


async def _app_events(request: web.Request) -> web.StreamResponse:
    """Relay the Runner's app-scoped invalidation stream byte-for-byte (阶段 C).

    Unlike ``_events``, there is no per-session relay accounting: the channel is
    app-scoped (no session ownership), so ``_acquire_event_actor`` /
    ``_release_event_relay`` do not apply (contract §4.2).
    """
    key = _key(request)
    try:
        stream = await _proxy(request.app).open_app_events(key)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    response = web.StreamResponse(
        status=200,
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
    try:
        await response.prepare(request)
        async for chunk in stream:
            await response.write(chunk)
        await response.write_eof()
    finally:
        await stream.close()
    return response


async def _stop(request: web.Request) -> web.Response:
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json() if request.can_read_body else {}
    client_message_id = body.get("client_message_id") if isinstance(body, dict) else None
    if (
        not isinstance(body, dict)
        or not isinstance(client_message_id, str)
        or (body.get("run_id") is not None and not isinstance(body["run_id"], str))
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    try:
        result = await _proxy(request.app).stop(
            key, session_id, run_id=body.get("run_id"), client_message_id=client_message_id
        )
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        if exc.status == 409:
            response_code = getattr(exc, "response_code", None)
            if response_code not in ("run_not_active", "runtime_control_rejected"):
                # Compatibility fallback for transports that only retain status.
                response_code = "run_not_active" if body.get("run_id") is not None else "runtime_control_rejected"
            return web.json_response({"code": response_code}, status=409)
        raise
    return web.json_response(result)


async def _resolve_interaction(request: web.Request) -> web.Response:
    """Forward a HITL interaction answer to the Runner (§4.1), transparently.

    The Runner owns the interaction's status: a 404 (unknown request) / 409
    (already resolved) must reach the control plane as that same status, not be
    folded into the container-gone signal. A genuinely unreachable container
    still maps to 409 runner_container_gone like every other session call.
    """
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    request_id = request.match_info["request_id"]
    body = await request.json()
    try:
        result = await _proxy(request.app).resolve_interaction(key, session_id, request_id, body)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        # Preserve the Runner's own 4xx interaction status (404 not_found / 409
        # already_resolved). The Runner set a JSON code body, but raise_for_status
        # dropped it; rebuild the code from the status so the control plane maps it.
        code = {404: "interaction_not_found", 409: "interaction_already_resolved"}.get(exc.status)
        if code is not None:
            return web.json_response({"code": code}, status=exc.status)
        raise
    return web.json_response(result)


async def _set_permission_mode(request: web.Request) -> web.Response:
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    try:
        result = await _proxy(request.app).set_permission_mode(key, session_id, body)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        if exc.status == 409:
            return web.json_response({"code": "runtime_control_rejected"}, status=409)
        raise
    return web.json_response(result)


async def _set_model(request: web.Request) -> web.Response:
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    try:
        result = await _proxy(request.app).set_model(key, session_id, body)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        if exc.status == 409:
            return web.json_response({"code": "runtime_control_rejected"}, status=409)
        raise
    return web.json_response(result)


async def _sessions_list(request: web.Request) -> web.Response:
    key = _key(request)
    try:
        return web.json_response(await _proxy(request.app).list_sessions(key))
    except RunnerStartingError:
        return web.json_response([])
    except RunnerNotReachableError:
        return web.json_response([])


async def _session_delete(request: web.Request) -> web.Response:
    """Forward a single transcript delete to the Runner (§4.8).

    The Runner owns the delete verdict: 409 ``session_busy`` / 500
    ``session_delete_failed`` must reach the control plane as that same status,
    not be folded into container-gone. raise_for_status dropped the Runner's JSON
    code body, so rebuild the code from the status for the gateway to map.
    """
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    try:
        result = await _proxy(request.app).delete_session(key, session_id)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        code = {409: "session_busy", 500: "session_delete_failed"}.get(exc.status)
        if code is not None:
            return web.json_response({"code": code}, status=exc.status)
        raise
    return web.json_response(result)


async def _session_delete_many(request: web.Request) -> web.Response:
    """Forward a batch transcript delete to the Runner (一键清空归档, §4.9)."""
    key = _key(request)
    body = await request.json()
    session_ids = body.get("session_ids") if isinstance(body, dict) else None
    if not isinstance(session_ids, list) or not all(isinstance(sid, str) for sid in session_ids):
        return web.json_response({"code": "invalid_request"}, status=422)
    try:
        result = await _proxy(request.app).delete_many(key, session_ids)
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except TimeoutError:
        # The runner JSON client budget elapsed. Answer a retryable code instead
        # of aiohttp's bare 504, which the control plane cannot map and turns
        # into an unhandled 500.
        logger.warning("delete-many timed out app=%s", key.app_id)
        return web.json_response({"code": "runtime_unavailable"}, status=503)
    return web.json_response(result)


async def _session_run_status(request: web.Request) -> web.Response:
    """Forward the read-only running/idle projection request to the Runner (§3.3).

    Best-effort display marker: a not-started / not-reachable container, or a
    stale Runner that predates the ``run-status`` endpoint (HTTP 404), all answer
    an empty projection (all idle) — mirroring the gateway's read-only fallback.
    """
    import aiohttp

    key = _key(request)
    body = await request.json()
    session_ids = body.get("session_ids") if isinstance(body, dict) else None
    if not isinstance(session_ids, list) or not all(isinstance(sid, str) for sid in session_ids):
        return web.json_response({"code": "invalid_request"}, status=422)
    try:
        result = await _proxy(request.app).run_statuses(key, session_ids)
    except RunnerStartingError:
        return web.json_response({})
    except RunnerNotReachableError:
        return web.json_response({})
    except aiohttp.ClientResponseError:
        return web.json_response({})
    return web.json_response(result)


async def _session_messages(request: web.Request) -> web.Response:
    key, session_id = _key(request), request.match_info["session_id"]
    try:
        return web.json_response(await _proxy(request.app).get_messages(key, session_id))
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()


async def _attachment_content(request: web.Request) -> web.Response:
    import aiohttp

    key, session_id = _key(request), request.match_info["session_id"]
    await _runtime_data_path(request, key)
    raw_download = request.query.get("download", "false")
    if raw_download not in {"true", "false"}:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    try:
        block_index = int(request.match_info["block_index"])
        if block_index < 0:
            raise ValueError
    except ValueError as error:
        raise web.HTTPNotFound(
            text=json.dumps({"code": "attachment_not_found"}), content_type="application/json"
        ) from error
    try:
        content, upstream_headers = await _proxy(request.app).get_attachment_content(
            key,
            session_id,
            request.match_info["message_uuid"],
            block_index,
            download=raw_download == "true",
        )
    except RunnerStartingError:
        return _runner_starting_response()
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as error:
        code = {
            404: "attachment_not_found",
            413: "attachment_too_large",
            415: "attachment_unsupported",
            422: "attachment_invalid",
        }.get(error.status)
        if code is not None:
            return web.json_response({"code": code}, status=error.status)
        raise
    headers = {
        name: upstream_headers[name]
        for name in ("Content-Disposition", "X-Content-Type-Options", "Cache-Control")
        if name in upstream_headers
    }
    return web.Response(
        body=content, content_type=upstream_headers.get("Content-Type", "application/octet-stream"), headers=headers
    )


async def _runtime_data_path(
    request: web.Request,
    key: RuntimeInstanceKey,
    *,
    body: dict[str, Any] | None = None,
) -> str:
    instance_id = request.query.get("instance_id")
    generation = request.query.get("generation")
    # query 优先；query 缺失时从已解析的 body 兜底。POST /messages 由 api 把
    # 运行时实例标识放在 body 里（inject_message），GET 附件路由则用 query。
    if (not instance_id or generation is None) and body is not None:
        if not instance_id:
            raw_instance = body.get("instance_id")
            instance_id = raw_instance if isinstance(raw_instance, str) else None
        if generation is None:
            raw_generation = body.get("generation")
            generation = str(raw_generation) if isinstance(raw_generation, int) else None
    if not instance_id or generation is None:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "runtime_identity_required"}), content_type="application/json"
        )
    try:
        generation_value = int(generation)
    except ValueError as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "runtime_identity_required"}), content_type="application/json"
        ) from error
    manager = _manager(request.app)
    data_path = await manager.data_path(key, instance_id=instance_id, generation=generation_value)
    if data_path is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    return data_path


async def _file_store(request: web.Request, key: RuntimeInstanceKey):
    factory = cast(_FileStoreFactory, request.app[_FILE_STORE_FACTORY_KEY])
    return factory(key, await _runtime_data_path(request, key))


def _entry_json(entry: WorkspaceEntry) -> dict[str, object]:
    return {
        "path": entry.path,
        "name": entry.name,
        "type": entry.kind.value,
        "size": entry.size,
        "mtime": entry.mtime_ns,
        "revision": entry.revision,
    }


def _page_json(page: WorkspacePage) -> dict[str, object]:
    return {
        "path": page.path,
        "entries": [_entry_json(entry) for entry in page.entries],
        "next_cursor": page.next_cursor,
        "truncated": page.truncated,
    }


_ACTIVE_MEDIA_TYPES = frozenset({"image/svg+xml", "text/css", "text/html", "text/javascript"})
_MEDIA_TYPES = {
    "css": "text/css",
    "csv": "text/csv",
    "gif": "image/gif",
    "htm": "text/html",
    "html": "text/html",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "js": "text/javascript",
    "json": "application/json",
    "md": "text/markdown",
    "pdf": "application/pdf",
    "png": "image/png",
    "svg": "image/svg+xml",
    "txt": "text/plain",
    "webp": "image/webp",
    "yaml": "application/yaml",
    "yml": "application/yaml",
}


def _media_type_for(name: str) -> str:
    _, _, extension = name.rpartition(".")
    return _MEDIA_TYPES.get(extension.lower(), "application/octet-stream")


def _file_json(file: WorkspaceFile) -> dict[str, object]:
    try:
        file.content.decode("utf-8")
        binary = False
    except UnicodeDecodeError:
        binary = True
    editable = not binary and not file.truncated
    return {
        **_entry_json(file.entry),
        "binary": binary,
        "media_type": _media_type_for(file.entry.name),
        "editable": editable,
        "truncated": file.truncated,
    }


def _workspace_path(raw: str | None, *, allow_root: bool = False) -> WorkspacePath:
    return WorkspacePath.parse(raw or "", allow_root=allow_root)


async def _workspace_body(request: web.Request) -> dict[str, object]:
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError) as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_request"}), content_type="application/json"
        ) from error
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    return body


def _workspace_bool(body: dict[str, object], field: str) -> bool:
    value = body.get(field, False)
    if not isinstance(value, bool):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    return value


async def _workspace_call(request: web.Request, operation):
    store = await _file_store(request, _key(request))

    def invoke():
        with store:
            return operation(store)

    task = asyncio.create_task(asyncio.to_thread(invoke))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise
    except WorkspaceEntryNotFound as error:
        raise web.HTTPNotFound(
            text=json.dumps({"code": "workspace_entry_not_found"}), content_type="application/json"
        ) from error
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden, WorkspaceInvalidMove) as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "workspace_invalid_path"}), content_type="application/json"
        ) from error
    except WorkspaceOperationTooLarge as error:
        raise web.HTTPRequestEntityTooLarge(
            max_size=0,
            actual_size=0,
            text=json.dumps({"code": "workspace_operation_too_large"}),
            content_type="application/json",
        ) from error
    except WorkspaceOperationUnsupported as error:
        raise web.HTTPUnprocessableEntity(
            text=json.dumps({"code": "workspace_operation_unsupported"}), content_type="application/json"
        ) from error
    except WorkspaceDestinationExists as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "workspace_entry_exists"}), content_type="application/json"
        ) from error
    except WorkspaceDirectoryNotEmpty as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "workspace_directory_not_empty"}), content_type="application/json"
        ) from error
    except (WorkspaceNotAFile, WorkspaceNotADirectory) as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "workspace_entry_type_conflict"}), content_type="application/json"
        ) from error
    except WorkspaceRevisionConflict as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "workspace_revision_conflict"}), content_type="application/json"
        ) from error
    except WorkspaceIOConflict as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "workspace_io_conflict"}), content_type="application/json"
        ) from error


async def _workspace_entries(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"), allow_root=True)
    try:
        limit = min(int(request.query.get("limit", "200")), 500)
    except ValueError as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_request"}), content_type="application/json"
        ) from error
    if limit < 1:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    cursor = request.query.get("cursor")
    page = await _workspace_call(request, lambda store: store.list_dir(path, cursor=cursor, limit=limit))
    return web.json_response(_page_json(page))


async def _workspace_file_read(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]()
    file = await _workspace_call(request, lambda store: store.read_file(path, max_bytes=max_bytes))
    return web.json_response(_file_json(file))


async def _workspace_file_raw(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]()
    file = await _workspace_call(request, lambda store: store.read_file(path, max_bytes=max_bytes))
    if file.truncated:
        raise web.HTTPRequestEntityTooLarge(
            max_size=max_bytes,
            actual_size=file.entry.size or max_bytes + 1,
            text=json.dumps({"code": "workspace_file_too_large"}),
            content_type="application/json",
        )

    etag = file.entry.revision
    headers = {
        "Cache-Control": "private, no-cache",
        "ETag": f'"{etag}"',
        "X-Content-Type-Options": "nosniff",
    }
    if request.if_none_match and any(candidate.value in {etag, "*"} for candidate in request.if_none_match):
        return web.Response(status=304, headers=headers)

    media_type = _media_type_for(file.entry.name)
    if media_type in _ACTIVE_MEDIA_TYPES:
        headers["Content-Disposition"] = "attachment"
    return web.Response(body=file.content, content_type=media_type, headers=headers)


async def _workspace_file_write(request: web.Request) -> web.Response:
    body = await _workspace_body(request)
    path = _workspace_path(body.get("path") if isinstance(body.get("path"), str) else None)
    content = body.get("content")
    if not isinstance(content, str):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    encoded = content.encode("utf-8")
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]()
    if len(encoded) > max_bytes:
        raise web.HTTPRequestEntityTooLarge(
            max_size=max_bytes,
            actual_size=len(encoded),
            text=json.dumps({"code": "workspace_file_too_large"}),
            content_type="application/json",
        )
    expected_revision = body.get("expected_revision")
    if expected_revision is not None and not isinstance(expected_revision, str):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    command = WriteFileCommand(
        path=path,
        content=encoded,
        create_only=_workspace_bool(body, "create_only"),
        expected_revision=expected_revision,
    )
    entry = await _workspace_call(request, lambda store: store.write_file(command))
    return web.json_response(_entry_json(entry))


async def _workspace_file_upload(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    try:
        reader = await request.multipart()
        field = await reader.next()
    except (AssertionError, ValueError) as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_request"}), content_type="application/json"
        ) from error
    if not isinstance(field, BodyPartReader) or field.name != "file" or not field.filename:
        raise web.HTTPBadRequest(text=json.dumps({"code": "no_file"}), content_type="application/json")
    if os.path.basename(field.filename) != path.parts[-1]:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")

    content = bytearray()
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]()
    while chunk := await field.read_chunk():
        content.extend(chunk)
        if len(content) > max_bytes:
            raise web.HTTPRequestEntityTooLarge(
                max_size=max_bytes,
                actual_size=len(content),
                text=json.dumps({"code": "workspace_file_too_large"}),
                content_type="application/json",
            )
    if await reader.next() is not None:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")

    command = WriteFileCommand(path=path, content=bytes(content), create_only=True)
    entry = await _workspace_call(request, lambda store: store.write_file(command))
    return web.json_response(_entry_json(entry))


async def _workspace_directory_create(request: web.Request) -> web.Response:
    body = await _workspace_body(request)
    path = body.get("path")
    command = CreateDirectoryCommand(
        path=_workspace_path(path if isinstance(path, str) else None),
        parents=_workspace_bool(body, "parents"),
    )
    entry = await _workspace_call(request, lambda store: store.create_directory(command))
    return web.json_response(_entry_json(entry))


async def _workspace_file_delete(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    await _workspace_call(request, lambda store: store.delete_file(path))
    return web.json_response({"deleted": True})


async def _workspace_directory_delete(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    raw_recursive = request.query.get("recursive", "false")
    if raw_recursive not in {"true", "false"}:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    command = DeleteDirectoryCommand(path=path, recursive=raw_recursive == "true")
    await _workspace_call(request, lambda store: store.delete_directory(command))
    return web.json_response({"deleted": True})


async def _workspace_rename(request: web.Request) -> web.Response:
    body = await _workspace_body(request)
    path = body.get("path")
    new_name = body.get("new_name")
    command = RenameCommand(
        source=_workspace_path(path if isinstance(path, str) else None),
        new_name=new_name if isinstance(new_name, str) else "",
        overwrite=_workspace_bool(body, "overwrite"),
    )
    entry = await _workspace_call(request, lambda store: store.rename(command))
    return web.json_response(_entry_json(entry))


async def _workspace_move(request: web.Request) -> web.Response:
    body = await _workspace_body(request)
    source = body.get("source")
    destination = body.get("destination")
    command = MoveCommand(
        source=_workspace_path(source if isinstance(source, str) else None),
        destination=_workspace_path(destination if isinstance(destination, str) else None),
        overwrite=_workspace_bool(body, "overwrite"),
    )
    entry = await _workspace_call(request, lambda store: store.move(command))
    return web.json_response(_entry_json(entry))


async def _files_list(request: web.Request) -> web.Response:
    if request.query.get("scope", "workspace") != "workspace":
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_scope"}), content_type="application/json")
    path = _workspace_path(request.query.get("path"), allow_root=True)
    page = await _workspace_call(request, lambda store: store.list_dir(path))
    return web.json_response({"scope": "workspace", "entries": [entry.name for entry in page.entries]})


async def _files_upload(request: web.Request) -> web.Response:
    reader = await request.multipart()
    field = await reader.next()
    if not isinstance(field, BodyPartReader):
        raise web.HTTPBadRequest(text=json.dumps({"code": "no_file"}), content_type="application/json")
    filename = os.path.basename(field.filename or "file") or "file"
    content = bytearray()
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]()
    while chunk := await field.read_chunk():
        content.extend(chunk)
        if len(content) > max_bytes:
            raise web.HTTPRequestEntityTooLarge(
                max_size=max_bytes,
                actual_size=len(content),
                text=json.dumps({"code": "workspace_file_too_large"}),
                content_type="application/json",
            )

    def upload(store):
        uploads = WorkspacePath.parse("uploads")
        try:
            store.create_directory(CreateDirectoryCommand(path=uploads))
        except WorkspaceDestinationExists:
            pass
        stem, extension = os.path.splitext(filename)
        version = 0
        while True:
            candidate_name = filename if version == 0 else f"{stem}-v{version}{extension}"
            candidate = WorkspacePath.parse(f"uploads/{candidate_name}")
            try:
                entry = store.write_file(
                    WriteFileCommand(path=candidate, content=bytes(content), create_only=True, mode=0o755)
                )
                return entry
            except WorkspaceDestinationExists:
                version += 1

    entry = await _workspace_call(request, upload)
    return web.json_response({"path": f"workspace/{entry.path}", "name": filename, "size": len(content)})


async def _files_delete(request: web.Request) -> web.Response:
    if request.query.get("scope", "workspace") != "workspace":
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_scope"}), content_type="application/json")
    path = _workspace_path(request.query.get("path"))
    await _workspace_call(request, lambda store: store.delete_file(path))
    return web.json_response({"deleted": True})


async def _attachment_upload(request: web.Request) -> web.Response:
    """Persist one role-scoped temporary attachment after fencing the runtime generation."""
    from core.agent_sdk.application.attachments.contracts import AttachmentScope
    from core.agent_sdk.application.attachments.errors import (
        AttachmentConflict,
        AttachmentInvalid,
        AttachmentIOError,
        AttachmentTooLarge,
    )

    key = _key(request)
    tenant_id = request.query.get("tenant_id")
    if not tenant_id:
        raise web.HTTPBadRequest(text=json.dumps({"code": "attachment_invalid"}), content_type="application/json")
    store_factory = cast(_AttachmentStoreFactory | None, request.app.get(_ATTACHMENT_STORE_FACTORY_KEY))
    if store_factory is None:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
        )
    data_path = await _runtime_data_path(request, key)

    try:
        reader = await request.multipart()
        field = await reader.next()
    except (AssertionError, ValueError) as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "attachment_invalid"}), content_type="application/json"
        ) from error
    if not isinstance(field, BodyPartReader) or field.name != "file" or not field.filename:
        raise web.HTTPBadRequest(text=json.dumps({"code": "no_file_uploaded"}), content_type="application/json")
    file_field = field

    upload_id = token_urlsafe(32)
    media_type = file_field.headers.get("Content-Type", "application/octet-stream").split(";", 1)[0].strip().lower()
    filename = os.path.basename(file_field.filename or "file") or "file"
    chunks: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=2)

    async def read_multipart() -> None:
        try:
            while chunk := await file_field.read_chunk():
                await chunks.put(chunk)
            if await reader.next() is not None:
                raise web.HTTPBadRequest(text=json.dumps({"code": "too_many_files"}), content_type="application/json")
        finally:
            await chunks.put(None)

    def chunk_iterator():
        while True:
            future = asyncio.run_coroutine_threadsafe(chunks.get(), loop)
            chunk = future.result()
            if chunk is None:
                return
            yield chunk

    def save_attachment():
        store: _AttachmentStoreLike = store_factory(key, data_path, scope)
        with store:
            return store.save(
                scope=scope,
                upload_id=upload_id,
                original_name=filename,
                declared_media_type=media_type,
                chunks=chunk_iterator(),
            )

    scope = AttachmentScope(tenant_id=tenant_id, app_id=key.app_id, runtime_role=key.role)
    state_store = _attachment_state_store(request.app)
    if state_store is None:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
        )
    try:
        await asyncio.to_thread(state_store.create_upload, scope, upload_id)
    except Exception as error:
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
        ) from error

    loop = asyncio.get_running_loop()
    reader_task = asyncio.create_task(read_multipart())
    save_task = asyncio.create_task(asyncio.to_thread(save_attachment))
    try:
        metadata = await save_task
        await reader_task
        await asyncio.to_thread(state_store.mark_ready, metadata)
    except AttachmentTooLarge as error:
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        raise web.HTTPRequestEntityTooLarge(
            max_size=0,
            actual_size=0,
            text=json.dumps({"code": "attachment_too_large"}),
            content_type="application/json",
        ) from error
    except AttachmentConflict as error:
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        raise web.HTTPConflict(
            text=json.dumps({"code": "attachment_conflict"}), content_type="application/json"
        ) from error
    except AttachmentInvalid as error:
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        raise web.HTTPUnprocessableEntity(
            text=json.dumps({"code": "attachment_invalid"}), content_type="application/json"
        ) from error
    except AttachmentIOError as error:
        reader_task.cancel()
        await asyncio.gather(reader_task, return_exceptions=True)
        raise web.HTTPServiceUnavailable(
            text=json.dumps({"code": "attachment_upload_unavailable"}), content_type="application/json"
        ) from error

    return web.json_response(
        {
            "upload_id": metadata.upload_id,
            "name": metadata.original_name,
            "media_type": metadata.media_type,
            "size": metadata.size,
            "width": metadata.width,
            "height": metadata.height,
            "expires_at": int(time.time()) + 3600,
        }
    )


def _backup_service(request: web.Request) -> WorkspaceBackupService | None:
    return cast(WorkspaceBackupService | None, request.app.get(_WORKSPACE_BACKUP_SERVICE_KEY))


def _backup_unavailable_response() -> web.HTTPServiceUnavailable:
    return web.HTTPServiceUnavailable(text=json.dumps({"code": "backup_not_enabled"}), content_type="application/json")


async def _workspace_backup_snapshot(request: web.Request) -> web.Response:
    """Manual snapshot trigger (contract §2.1) — packs claude/ + workspace/ and uploads.

    Shares the periodic scheduler's packing function and per-(app, role)
    in-flight registry; retention cleanup runs after the upload and never fails
    the response.
    """
    key = _key(request)
    service = _backup_service(request)
    if service is None or not service.is_available():
        raise _backup_unavailable_response()
    data_path = _derived_data_path(request, key)
    try:
        result = await service.snapshot(app_id=key.app_id, role=key.role.value, app_root=data_path)
    except BackupNotAvailableError:
        raise _backup_unavailable_response() from None
    except BackupInProgressError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "backup_in_progress"}), content_type="application/json"
        ) from error
    except BackupTooLargeError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "backup_too_large"}), content_type="application/json"
        ) from error
    except NothingToBackupError:
        # published 从未开跑过 / 无 workspace+claude 时属于「无可备份」,不是错误
        return web.json_response({"empty": True})
    except BackupIOError as error:
        raise web.HTTPInternalServerError(
            text=json.dumps({"code": "backup_io_error"}), content_type="application/json"
        ) from error
    return web.json_response(
        {"snapshot_key": result.snapshot_key, "size_bytes": result.size_bytes, "time": result.time}
    )


async def _workspace_backup_restore(request: web.Request) -> web.Response:
    """Restore one snapshot (contract §2.2) — download, extract, atomic swap.

    The node is the authoritative container-state check: a non-stopped
    container is refused before any download starts. Check order follows the
    contract preconditions: availability, body shape, container stopped, then
    the service's key-prefix validation and in-flight lock.
    """
    key = _key(request)
    service = _backup_service(request)
    if service is None or not service.is_available():
        raise _backup_unavailable_response()
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        body = None
    snapshot_key = body.get("snapshot_key") if isinstance(body, dict) else None
    if not isinstance(snapshot_key, str) or not snapshot_key:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_snapshot_key"}), content_type="application/json")
    manager = _manager(request.app)
    status = await manager.self_check(key)
    if status is not None and getattr(status, "running", False):
        raise web.HTTPConflict(text=json.dumps({"code": "container_running"}), content_type="application/json")
    data_path = _derived_data_path(request, key)
    try:
        await service.restore(app_id=key.app_id, role=key.role.value, app_root=data_path, snapshot_key=snapshot_key)
    except BackupNotAvailableError:
        raise _backup_unavailable_response() from None
    except InvalidSnapshotKeyError as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_snapshot_key"}), content_type="application/json"
        ) from error
    except RestoreInProgressError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "restore_in_progress"}), content_type="application/json"
        ) from error
    except SnapshotNotFoundError as error:
        raise web.HTTPNotFound(
            text=json.dumps({"code": "snapshot_not_found"}), content_type="application/json"
        ) from error
    except RestoreIOError as error:
        raise web.HTTPInternalServerError(
            text=json.dumps({"code": "restore_io_error"}), content_type="application/json"
        ) from error
    except BackupIOError as error:
        # _require_available raises this when OSS storage construction fails; mirror
        # the snapshot route's mapping so the client gets a JSON error, not a bare 500.
        raise web.HTTPInternalServerError(
            text=json.dumps({"code": "backup_io_error"}), content_type="application/json"
        ) from error
    return web.json_response({"restored": True})


def _make_startup_cleanup(cleaner: _ContainerCleaner | None) -> Callable[[web.Application], Awaitable[None]]:
    async def _on_startup(_app: web.Application) -> None:
        if cleaner is not None:
            await cleaner.remove_labelled()

    return _on_startup


def set_identity_switched_hook(app: web.Application, hook: Callable[[str], Awaitable[None]]) -> None:
    """Wire the identity-switch convergence hook after the app is assembled.

    ``create_node_app`` receives the hook as an optional param, but the real
    convergence closure needs the Heartbeat instance, which the entrypoint only
    builds in ``_attach_heartbeat`` *after* the app exists — so the entrypoint
    calls this setter to attach it. ``_self_config`` invokes it (with the old
    effective id) whenever a push switches the node's identity.
    """
    app[_IDENTITY_SWITCHED_HOOK_KEY] = hook


def create_node_app(
    *,
    node_id: str,
    container_manager: _ContainerManagerLike,
    runner_proxy: _RunnerProxyLike,
    file_store_factory: Callable[[RuntimeInstanceKey, str | None], Any],
    apps_root: str,
    workspace_file_max_bytes: int | Callable[[], int] = 15 * 1024 * 1024,
    container_cleaner: _ContainerCleaner | None = None,
    redis_state: Any | None = None,
    attachment_store_factory: Callable[[RuntimeInstanceKey, str, AttachmentScope], _AttachmentStoreLike] | None = None,
    attachment_state_store: object | None = None,
    control_token: str,
    runner_tokens: object,
    tool_caller: _ToolCallerLike | None = None,
    workspace_import_runner: Callable[..., Any] | None = None,
    workspace_git_runner: Callable[..., Any] | None = None,
    workspace_container_uid: int | None = None,
    platform_config_provider: Callable[[], dict[str, Any]] | None = None,
    workspace_backup_service: WorkspaceBackupService | None = None,
    service_state: Callable[[], str | None] = lambda: "serving",
    self_config_applier: Callable[[bool, str | None, str | None, dict | None], str | None] | None = None,
    identity_switched_hook: Callable[[str], Awaitable[None]] | None = None,
) -> web.Application:
    if not control_token:
        raise ValueError("control_token is required")
    # A callable is resolved per request (config-pull refreshes land without an
    # app rebuild); a static int is wrapped into a constant getter so handlers
    # share one read shape. Either way the AppKey always holds a callable.
    if callable(workspace_file_max_bytes):
        workspace_file_max_bytes_getter: Callable[[], int] = workspace_file_max_bytes
    else:
        if workspace_file_max_bytes < 1:
            raise ValueError("workspace_file_max_bytes must be positive")
        workspace_file_max_bytes_getter = lambda: workspace_file_max_bytes  # noqa: E731
    # CR F3: static ceiling only — workspace limits are enforced per request by the
    # handlers via the getter above (config-pull live); oversize transport bodies fall
    # through to _normalize_oversize_body for the JSON contract.
    app = web.Application(
        client_max_size=_REQUEST_BODY_HARD_LIMIT_BYTES,
        middlewares=[
            _normalize_oversize_body,
            _authenticate_control_plane,
            _authenticate_runner_outbound,
            _require_serving_state,
        ],
    )
    app[_NODE_ID_KEY] = node_id
    app[_MANAGER_KEY] = container_manager
    app[_PROXY_KEY] = runner_proxy
    app[_FILE_STORE_FACTORY_KEY] = file_store_factory
    app[_CLEANER_KEY] = container_cleaner
    app[_REDIS_STATE_KEY] = redis_state
    app[_WIPE_RUNNING_KEY] = {"running": False, "error": None, "task": None}
    app[_SERVICE_STATE_KEY] = service_state
    app[_SELF_CONFIG_APPLIER_KEY] = self_config_applier or (lambda *args: None)
    app[_IDENTITY_SWITCHED_HOOK_KEY] = identity_switched_hook
    app[_WORKSPACE_FILE_MAX_BYTES_KEY] = workspace_file_max_bytes_getter
    if attachment_store_factory is not None:
        app[_ATTACHMENT_STORE_FACTORY_KEY] = attachment_store_factory
    if attachment_state_store is not None:
        app[_ATTACHMENT_STATE_STORE_KEY] = attachment_state_store
    app[_CONTROL_TOKEN_KEY] = control_token
    app[_RUNNER_TOKENS_KEY] = runner_tokens
    app[_APPS_ROOT_KEY] = apps_root
    app[_SESSION_ACTOR_KEY] = {}
    app[_SESSION_EVENT_RELAYS_KEY] = {}
    if tool_caller is not None:
        app[_TOOL_CALLER_KEY] = tool_caller

    # Bound only long archive commits. Short download writes use asyncio's
    # default pool, allowing queued imports to keep emitting NDJSON progress.
    workspace_import_commit_executor = (
        None
        if workspace_import_runner is not None
        else ThreadPoolExecutor(max_workers=_WORKSPACE_IMPORT_WORKERS, thread_name_prefix="workspace-import")
    )

    def default_workspace_import(*, data_path, tool_use_id, parameters, app_id, runtime_role, serving):
        config = platform_config_provider() if platform_config_provider is not None else {}
        return run_workspace_import(
            data_path=Path(data_path),
            tool_use_id=tool_use_id,
            url=parameters.get("url"),
            dest=parameters.get("dest"),
            unpack=parameters.get("unpack", "none"),
            proxy_url=proxy_url_from_platform_config(config),
            limits=limits_from_platform_config(config),
            app_id=app_id,
            runtime_role=runtime_role,
            serving=serving,
            commit_executor=workspace_import_commit_executor,
            container_uid=workspace_container_uid,
        )

    app[_WORKSPACE_IMPORT_KEY] = workspace_import_runner or default_workspace_import

    def default_workspace_git(*, data_path, tool_use_id, parameters, app_id, runtime_role, serving):
        from core.agent_sdk.node.workspace.git_executor import run_workspace_git

        config = platform_config_provider() if platform_config_provider is not None else {}
        return run_workspace_git(
            data_path=Path(data_path),
            operation=parameters.get("operation"),
            path=parameters.get("path"),
            url=parameters.get("url"),
            remote=parameters.get("remote", "origin"),
            ref=parameters.get("ref"),
            branch=parameters.get("branch"),
            allow_push=parameters.get("allow_push", False),
            auth=parameters.get("auth"),
            credential_ref_id=parameters.get("credential_ref_id"),
            tool_use_id=tool_use_id,
            proxy_url=proxy_url_from_platform_config(config),
            limits=limits_from_platform_config(config),
            app_id=app_id,
            runtime_role=runtime_role,
            serving=serving,
            container_uid=workspace_container_uid,
        )

    app[_WORKSPACE_GIT_KEY] = workspace_git_runner or default_workspace_git
    if workspace_import_commit_executor is not None:

        async def close_workspace_import_commit_executor(_app: web.Application) -> None:
            # aiohttp has already drained request handlers at on_cleanup. Shutdown
            # itself waits for worker threads, so keep that wait off the loop too.
            await asyncio.to_thread(workspace_import_commit_executor.shutdown, wait=True)

        app.on_cleanup.append(close_workspace_import_commit_executor)
    if workspace_backup_service is not None:
        app[_WORKSPACE_BACKUP_SERVICE_KEY] = workspace_backup_service

    app.router.add_get("/health", _health)
    prefix = "/nodes/apps/{app_id}/roles/{runtime_role}"
    app.router.add_post(f"{prefix}/ensure", _ensure)
    app.router.add_post(f"{prefix}/instances/stop", _instance_stop)
    app.router.add_post(f"{prefix}/destroy", _destroy)
    app.router.add_post("/nodes/self-config", _self_config)
    app.router.add_post("/nodes/wipe-apps-content", _wipe_apps_content)
    app.router.add_post(f"{prefix}/recreate", _recreate)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/messages", _messages)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runs", _runs)
    app.router.add_post(f"{prefix}/internal/completions", _completion)
    app.router.add_post(f"{prefix}/internal/tool-call", _tool_call)
    app.router.add_post(f"{prefix}/internal/event-report", _event_report)
    app.router.add_get(f"{prefix}/sessions/{{session_id}}/events", _events)
    app.router.add_get(f"{prefix}/app-events", _app_events)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/stop", _stop)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/interactions/{{request_id}}/resolve", _resolve_interaction)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runtime/permission-mode", _set_permission_mode)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runtime/model", _set_model)
    app.router.add_get(
        f"{prefix}/sessions/{{session_id}}/messages/{{message_uuid}}/attachments/{{block_index}}/content",
        _attachment_content,
    )
    app.router.add_get(f"{prefix}/sessions", _sessions_list)
    app.router.add_get(f"{prefix}/sessions/{{session_id}}/messages", _session_messages)
    app.router.add_delete(f"{prefix}/sessions/{{session_id}}", _session_delete)
    app.router.add_post(f"{prefix}/sessions/delete-many", _session_delete_many)
    app.router.add_post(f"{prefix}/sessions/run-status", _session_run_status)
    app.router.add_get(f"{prefix}/files", _files_list)
    app.router.add_post(f"{prefix}/files", _files_upload)
    app.router.add_post(f"{prefix}/attachments/uploads", _attachment_upload)
    app.router.add_delete(f"{prefix}/files", _files_delete)
    app.router.add_get(f"{prefix}/workspace/entries", _workspace_entries)
    app.router.add_get(f"{prefix}/workspace/file", _workspace_file_read)
    app.router.add_get(f"{prefix}/workspace/raw", _workspace_file_raw)
    app.router.add_put(f"{prefix}/workspace/file", _workspace_file_write)
    app.router.add_post(f"{prefix}/workspace/upload", _workspace_file_upload)
    app.router.add_post(f"{prefix}/workspace/directory", _workspace_directory_create)
    app.router.add_delete(f"{prefix}/workspace/file", _workspace_file_delete)
    app.router.add_delete(f"{prefix}/workspace/directory", _workspace_directory_delete)
    app.router.add_post(f"{prefix}/workspace/rename", _workspace_rename)
    app.router.add_post(f"{prefix}/workspace/move", _workspace_move)
    app.router.add_post(f"{prefix}/workspace-backup/snapshot", _workspace_backup_snapshot)
    app.router.add_post(f"{prefix}/workspace-backup/restore", _workspace_backup_restore)

    app.on_startup.append(_make_startup_cleanup(container_cleaner))
    return app

"""Role-scoped control-plane HTTP surface for one Agent Node."""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node.container_manager import RuntimeIdentityConflictError
from core.agent_sdk.node.runner_proxy import RunnerNotReachableError

logger = logging.getLogger(__name__)

_NODE_ID_KEY = web.AppKey("node_id", str)
_MANAGER_KEY = web.AppKey("container_manager", object)
_PROXY_KEY = web.AppKey("runner_proxy", object)
_FILE_STORE_FACTORY_KEY = web.AppKey("file_store_factory", object)
_APPS_ROOT_KEY = web.AppKey("apps_root", str)
_RECREATE_DRAIN_TIMEOUT_SECONDS = 5.0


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
        expected_data_path: str | None = None,
    ) -> str | None: ...
    async def data_path(self, key: RuntimeInstanceKey, *, instance_id: str, generation: int) -> str | None: ...


class _RunnerEventStream(Protocol):
    def __aiter__(self) -> AsyncIterator[bytes]: ...
    async def close(self) -> None: ...


class _RunnerProxyLike(Protocol):
    async def open_events(self, key: RuntimeInstanceKey, session_id: str) -> _RunnerEventStream: ...
    async def inject_message(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def stop(self, key: RuntimeInstanceKey, session_id: str) -> dict[str, Any]: ...
    async def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> Any: ...
    async def set_permission_mode(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def set_model(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> Any: ...
    async def drain(self, key: RuntimeInstanceKey, timeout: float) -> dict[str, Any]: ...
    async def list_sessions(self, key: RuntimeInstanceKey) -> Any: ...
    async def get_messages(self, key: RuntimeInstanceKey, session_id: str) -> Any: ...


class _ContainerCleaner(Protocol):
    async def remove_labelled(self) -> list[str]: ...


def _container_gone_response() -> web.Response:
    return web.json_response({"code": "runner_container_gone"}, status=409)


def _key(request: web.Request) -> RuntimeInstanceKey:
    try:
        role = RuntimeRole(request.match_info["runtime_role"])
    except ValueError as error:
        raise web.HTTPBadRequest(
            text=json.dumps({"code": "invalid_runtime_role"}), content_type="application/json"
        ) from error
    return RuntimeInstanceKey(app_id=request.match_info["app_id"], role=role)


async def _lifecycle_body(
    request: web.Request, *, require_path: bool
) -> tuple[str, int, str | None, dict[str, str] | None]:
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
    path = body.get("local_data_path")
    if require_path and (not isinstance(path, str) or not path):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    runtime_env = body.get("runtime_env")
    if runtime_env is not None and not isinstance(runtime_env, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    normalized_env = {str(k): str(v) for k, v in runtime_env.items()} if runtime_env else None
    return body["instance_id"], body["generation"], _trusted_data_path(request, path), normalized_env


def _trusted_data_path(request: web.Request, value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    root = Path(request.app[_APPS_ROOT_KEY]).resolve()
    path = Path(value).resolve()
    if path == root or root not in path.parents:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_data_path"}), content_type="application/json")
    return str(path)


async def _ensure(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, data_path, runtime_env = await _lifecycle_body(request, require_path=True)
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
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


async def _destroy(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, data_path, _ = await _lifecycle_body(request, require_path=True)
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    try:
        trusted_data_path = await manager.destroy(
            key,
            instance_id=instance_id,
            generation=generation,
            expected_data_path=data_path,
        )
    except RuntimeIdentityConflictError as error:
        raise web.HTTPConflict(
            text=json.dumps({"code": "runtime_identity_conflict"}), content_type="application/json"
        ) from error
    if trusted_data_path is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    try:
        shutil.rmtree(trusted_data_path, ignore_errors=True)
    except Exception:
        logger.warning("Failed to remove local dir for %s/%s", key.app_id, key.role.value, exc_info=True)
    return web.json_response({"destroyed": True})


async def _recreate(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, _, _ = await _lifecycle_body(request, require_path=False)
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    try:
        await proxy.drain(key, _RECREATE_DRAIN_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("Drain before recreate failed for %s/%s", key.app_id, key.role.value, exc_info=True)
    trusted_data_path = await manager.destroy(key, instance_id=instance_id, generation=generation)
    if trusted_data_path is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    return web.json_response({"destroyed": True})


async def _messages(request: web.Request) -> web.Response:
    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    try:
        result = await request.app[_PROXY_KEY].inject_message(key, session_id, body)
    except RunnerNotReachableError:
        return _container_gone_response()
    return web.json_response(result)


async def _events(request: web.Request) -> web.StreamResponse:
    key, session_id = _key(request), request.match_info["session_id"]
    try:
        stream = await request.app[_PROXY_KEY].open_events(key, session_id)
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
    key, session_id = _key(request), request.match_info["session_id"]
    try:
        result = await request.app[_PROXY_KEY].stop(key, session_id)
    except RunnerNotReachableError:
        return _container_gone_response()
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
        result = await request.app[_PROXY_KEY].resolve_interaction(key, session_id, request_id, body)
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
        result = await request.app[_PROXY_KEY].set_permission_mode(key, session_id, body)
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
        result = await request.app[_PROXY_KEY].set_model(key, session_id, body)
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
        return web.json_response(await request.app[_PROXY_KEY].list_sessions(key))
    except RunnerNotReachableError:
        return web.json_response([])


async def _session_messages(request: web.Request) -> web.Response:
    key, session_id = _key(request), request.match_info["session_id"]
    try:
        return web.json_response(await request.app[_PROXY_KEY].get_messages(key, session_id))
    except RunnerNotReachableError:
        return _container_gone_response()


async def _file_store(request: web.Request, key: RuntimeInstanceKey):
    instance_id = request.query.get("instance_id")
    generation = request.query.get("generation")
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
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    data_path = await manager.data_path(key, instance_id=instance_id, generation=generation_value)
    if data_path is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")
    return request.app[_FILE_STORE_FACTORY_KEY](key, data_path)


async def _files_list(request: web.Request) -> web.Response:
    scope = request.query.get("scope", "workspace")
    entries = (await _file_store(request, _key(request))).list(scope)
    return web.json_response({"scope": scope, "entries": entries})


async def _files_upload(request: web.Request) -> web.Response:
    store = await _file_store(request, _key(request))
    reader = await request.multipart()
    field = await reader.next()
    if field is None:
        raise web.HTTPBadRequest(text=json.dumps({"code": "no_file"}), content_type="application/json")
    filename = field.filename or "file"
    content = await field.read(decode=False)
    rel_path = store.enforce_upload_naming(filename)
    store.write(rel_path, content)
    return web.json_response({"path": rel_path, "name": filename, "size": len(content)})


async def _files_delete(request: web.Request) -> web.Response:
    scope = request.query.get("scope", "workspace")
    rel = request.query.get("path", "")
    (await _file_store(request, _key(request))).delete(f"{scope}/{rel}" if rel else scope)
    return web.json_response({"deleted": True})


def _make_startup_cleanup(cleaner: _ContainerCleaner | None) -> Callable[[web.Application], Awaitable[None]]:
    async def _on_startup(_app: web.Application) -> None:
        if cleaner is not None:
            await cleaner.remove_labelled()

    return _on_startup


def create_node_app(
    *,
    node_id: str,
    container_manager: _ContainerManagerLike,
    runner_proxy: _RunnerProxyLike,
    file_store_factory: Callable[[RuntimeInstanceKey, str | None], Any],
    apps_root: str,
    container_cleaner: _ContainerCleaner | None = None,
) -> web.Application:
    app = web.Application()
    app[_NODE_ID_KEY] = node_id
    app[_MANAGER_KEY] = container_manager
    app[_PROXY_KEY] = runner_proxy
    app[_FILE_STORE_FACTORY_KEY] = file_store_factory
    app[_APPS_ROOT_KEY] = apps_root

    prefix = "/nodes/apps/{app_id}/roles/{runtime_role}"
    app.router.add_post(f"{prefix}/ensure", _ensure)
    app.router.add_post(f"{prefix}/destroy", _destroy)
    app.router.add_post(f"{prefix}/recreate", _recreate)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/messages", _messages)
    app.router.add_get(f"{prefix}/sessions/{{session_id}}/events", _events)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/stop", _stop)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/interactions/{{request_id}}/resolve", _resolve_interaction)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runtime/permission-mode", _set_permission_mode)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runtime/model", _set_model)
    app.router.add_get(f"{prefix}/sessions", _sessions_list)
    app.router.add_get(f"{prefix}/sessions/{{session_id}}/messages", _session_messages)
    app.router.add_get(f"{prefix}/files", _files_list)
    app.router.add_post(f"{prefix}/files", _files_upload)
    app.router.add_delete(f"{prefix}/files", _files_delete)

    app.on_startup.append(_make_startup_cleanup(container_cleaner))
    return app

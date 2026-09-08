"""Node Agent HTTP surface (§4) — the control-plane-facing node API.

An aiohttp application the control plane (Console API) reaches over the internal
network. It is a thin transport hop: ``ensure`` drives the Task 8
``ContainerManager`` (cold-start rebuild), ``sessions/*`` are proxied to the
container's Runner via ``RunnerProxy`` (SSE forwarded verbatim), and ``files`` go
straight through ``LocalFileStore`` on the host — so file management works even
when no container is running (contract §4).

Security posture (G-12): no application-layer auth here; the port is reachable
only from the control-plane network and is never public. On startup the node
sweeps any leftover ``agentforge-app`` containers (keeping their host dirs), so a
restart never leaves orphaned containers behind.

Backend-neutral: no ``claude_agent_sdk`` / ``docker`` import — Docker stays behind
the injected container manager / cleaner.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol

from aiohttp import web

from core.agent_sdk.node.runner_proxy import RunnerNotReachableError

logger = logging.getLogger(__name__)

_NODE_ID_KEY = web.AppKey("node_id", str)
_MANAGER_KEY = web.AppKey("container_manager", object)
_PROXY_KEY = web.AppKey("runner_proxy", object)
_FILE_STORE_FACTORY_KEY = web.AppKey("file_store_factory", object)
_APPS_ROOT_KEY = web.AppKey("apps_root", str)

# Graceful-drain budget (seconds) applied before a config-save rebuild tears the
# container down. Bounds the wait so a stuck run never blocks the rebuild — the
# drain is best-effort and teardown proceeds on timeout regardless.
_RECREATE_DRAIN_TIMEOUT_SECONDS = 5.0


class _ContainerManagerLike(Protocol):
    async def ensure(
        self, app_id: str, node_id: str, data_path: str, runtime_env: dict[str, Any] | None = None
    ) -> Any: ...
    async def stop(self, app_id: str) -> None: ...
    async def destroy(self, app_id: str) -> None: ...


class _RunnerEventStream(Protocol):
    def __aiter__(self) -> AsyncIterator[bytes]: ...
    async def close(self) -> None: ...


class _RunnerProxyLike(Protocol):
    def stream_sse(self, app_id: str, session_id: str, body: dict[str, Any]) -> AsyncIterator[bytes]: ...
    async def open_events(self, app_id: str, session_id: str) -> _RunnerEventStream: ...
    def stream_events(self, app_id: str, session_id: str) -> AsyncIterator[bytes]: ...
    async def inject_message(self, app_id: str, session_id: str, body: dict[str, Any]) -> Any: ...
    async def stop(self, app_id: str, session_id: str) -> dict[str, Any]: ...
    async def drain(self, app_id: str, timeout: float) -> dict[str, Any]: ...
    async def list_sessions(self, app_id: str) -> Any: ...
    async def get_messages(self, app_id: str, session_id: str) -> Any: ...


class _ContainerCleaner(Protocol):
    """Removes leftover labelled containers on startup (keeps host dirs)."""

    async def remove_labelled(self) -> list[str]: ...


# Wire code the Console recognizes as "the container is physically gone" — a
# serviceable app whose container was removed out-of-band. Distinct from a bare
# 500 so the Console can catch it, flip the DB row UNAVAILABLE, and drive a
# credentialed rebuild. 409 (same family as the AppInstance* faults).
_CONTAINER_GONE_CODE = "runner_container_gone"


def _container_gone_response() -> web.Response:
    return web.json_response({"code": _CONTAINER_GONE_CODE}, status=409)


def _app_data_path(request: web.Request, app_id: str) -> str:
    return f"{request.app[_APPS_ROOT_KEY].rstrip('/')}/{app_id}"


async def _ensure(request: web.Request) -> web.Response:
    app_id = request.match_info["app_id"]
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    node_id = request.app[_NODE_ID_KEY]
    runtime_env = await _read_runtime_env(request)
    await manager.ensure(app_id, node_id, _app_data_path(request, app_id), runtime_env=runtime_env)
    return web.json_response({"ensured": True})


async def _read_runtime_env(request: web.Request) -> dict[str, str] | None:
    """Read the optional per-agent env increment off the ensure body.

    ``ensure`` is posted three ways: with a ``runtime_env`` (provisioning has the
    resolved config), with an empty/absent body (lazy cold-start, restart sweep),
    or with a body that carries no env. All must succeed — a missing or malformed
    body simply means "no per-agent env", never a 400.
    """
    if not request.can_read_body:
        return None
    try:
        body = await request.json()
    except (ValueError, json.JSONDecodeError):
        return None
    if not isinstance(body, dict):
        return None
    runtime_env = body.get("runtime_env")
    if not isinstance(runtime_env, dict):
        return None
    return {str(k): str(v) for k, v in runtime_env.items()}


async def _destroy(request: web.Request) -> web.Response:
    """Tear down the App's container and remove its local data dir (option A: full).

    This is the **app-deletion** path: it removes both the container and the
    bind-mounted data dir. For a config-change rebuild use ``/recreate`` instead,
    which keeps the data dir — do NOT route rebuilds here or session transcripts
    and workspace files are lost.

    Container removal is the point of this call; the local-dir removal is
    best-effort — a missing or partially-removed dir must not fail the request
    (the container is already gone, and a stale dir is harmless). The dir is the
    App's own ``{apps_root}/{app_id}`` subtree (workspace + claude), never outside.
    """
    app_id = request.match_info["app_id"]
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    await manager.destroy(app_id)
    app_dir = _app_data_path(request, app_id)
    try:
        shutil.rmtree(app_dir, ignore_errors=True)
    except Exception:
        logger.warning("Failed to remove local dir for app %s", app_id, exc_info=True)
    return web.json_response({"destroyed": True})


async def _recreate(request: web.Request) -> web.Response:
    """Tear down the App's container but KEEP its local data dir (rebuild path).

    Used when a config change must take effect: the container carries its config
    as start-time env, so it has to be torn down and re-ensured. The bind-mounted
    data dir (workspace + claude/session transcripts) is persistent and MUST
    survive — the next ``ensure`` rebuilds the container and re-mounts the same
    dir. Only true app deletion (``/destroy``) may remove the data dir.
    """
    app_id = request.match_info["app_id"]
    manager: _ContainerManagerLike = request.app[_MANAGER_KEY]
    # Graceful stop before teardown: interrupt any in-flight run and wait for its
    # agent_stopped terminal to fan out over the live events stream, so the
    # front-end sees a neutral stop instead of a hard-cut mid-reply. Best-effort —
    # a drain timeout/failure (or a container already gone) must NEVER block the
    # rebuild, or a config change would never take effect. Teardown always proceeds.
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    try:
        await proxy.drain(app_id, _RECREATE_DRAIN_TIMEOUT_SECONDS)
    except Exception:
        logger.warning("Drain before recreate failed for app %s; destroying anyway", app_id, exc_info=True)
    await manager.destroy(app_id)
    return web.json_response({"destroyed": True})


async def _messages(request: web.Request) -> web.Response:
    """Inject a message into the session; returns the Runner's JSON ack.

    Events are not streamed here — the client subscribes to the session-level
    events channel (GET .../events). This hop just forwards the injection.

    A ``RunnerNotReachableError`` means the container is physically gone (the
    control plane had it serviceable, but it was removed out-of-band and Part 1's
    self_check dropped the stale ref). Surface it as a distinct 409
    ``runner_container_gone`` — never a bare 500 — so the Console can flip the DB
    row UNAVAILABLE and drive a credentialed rebuild.
    """
    app_id = request.match_info["app_id"]
    session_id = request.match_info["session_id"]
    body = await request.json()
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    try:
        result = await proxy.inject_message(app_id, session_id, body)
    except RunnerNotReachableError:
        return _container_gone_response()
    return web.json_response(result)


async def _events(request: web.Request) -> web.StreamResponse:
    """Forward the Runner's session-level events SSE (GET) verbatim."""
    app_id = request.match_info["app_id"]
    session_id = request.match_info["session_id"]
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]

    try:
        stream = await proxy.open_events(app_id, session_id)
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
    app_id = request.match_info["app_id"]
    session_id = request.match_info["session_id"]
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    try:
        result = await proxy.stop(app_id, session_id)
    except RunnerNotReachableError:
        return _container_gone_response()
    return web.json_response(result)


async def _sessions_list(request: web.Request) -> web.Response:
    app_id = request.match_info["app_id"]
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    # Listing is a read-only enumeration: before the container's Runner is
    # reachable (cold start still rebuilding, or just swept on restart) there are
    # no sessions to enumerate, so answer an empty list rather than a 500. The
    # control plane's detail probe drives the "initializing" wait that pulls the
    # container up; send/stop/messages still surface not-reachable as a fault.
    try:
        return web.json_response(await proxy.list_sessions(app_id))
    except RunnerNotReachableError:
        return web.json_response([])


async def _session_messages(request: web.Request) -> web.Response:
    app_id = request.match_info["app_id"]
    session_id = request.match_info["session_id"]
    proxy: _RunnerProxyLike = request.app[_PROXY_KEY]
    # This is the front-end detail probe's history-hydrate call, and it doubles as
    # the liveness probe for a serviceable session. A RunnerNotReachableError here
    # means the container is physically gone (Part 1's self_check dropped the stale
    # ref) — surface a distinct 409 ``runner_container_gone`` so the Console detail
    # endpoint can flip the row UNAVAILABLE, drive a credentialed rebuild, and
    # report initializing (the probe then polls to recovery). Unlike list (a pure
    # enumeration that answers [] while a container cold-starts), a session's
    # history read must not silently claim "no history" for a vanished container —
    # that would strand a ready session with no path back.
    try:
        return web.json_response(await proxy.get_messages(app_id, session_id))
    except RunnerNotReachableError:
        return _container_gone_response()


def _file_store(request: web.Request, app_id: str):
    factory = request.app[_FILE_STORE_FACTORY_KEY]
    return factory(app_id)


async def _files_list(request: web.Request) -> web.Response:
    app_id = request.match_info["app_id"]
    scope = request.query.get("scope", "workspace")
    store = _file_store(request, app_id)
    entries = store.list(scope)
    return web.json_response({"scope": scope, "entries": entries})


async def _files_upload(request: web.Request) -> web.Response:
    app_id = request.match_info["app_id"]
    store = _file_store(request, app_id)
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
    app_id = request.match_info["app_id"]
    scope = request.query.get("scope", "workspace")
    rel = request.query.get("path", "")
    store = _file_store(request, app_id)
    store.delete(f"{scope}/{rel}" if rel else scope)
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
    file_store_factory: Callable[[str], Any],
    apps_root: str,
    container_cleaner: _ContainerCleaner | None = None,
) -> web.Application:
    """Build the Node Agent aiohttp app wired to the Task 8 components."""
    app = web.Application()
    app[_NODE_ID_KEY] = node_id
    app[_MANAGER_KEY] = container_manager
    app[_PROXY_KEY] = runner_proxy
    app[_FILE_STORE_FACTORY_KEY] = file_store_factory
    app[_APPS_ROOT_KEY] = apps_root

    app.router.add_post("/nodes/apps/{app_id}/ensure", _ensure)
    app.router.add_post("/nodes/apps/{app_id}/destroy", _destroy)
    app.router.add_post("/nodes/apps/{app_id}/recreate", _recreate)
    app.router.add_post("/nodes/apps/{app_id}/sessions/{session_id}/messages", _messages)
    app.router.add_get("/nodes/apps/{app_id}/sessions/{session_id}/events", _events)
    app.router.add_post("/nodes/apps/{app_id}/sessions/{session_id}/stop", _stop)
    app.router.add_get("/nodes/apps/{app_id}/sessions", _sessions_list)
    app.router.add_get("/nodes/apps/{app_id}/sessions/{session_id}/messages", _session_messages)
    app.router.add_get("/nodes/apps/{app_id}/files", _files_list)
    app.router.add_post("/nodes/apps/{app_id}/files", _files_upload)
    app.router.add_delete("/nodes/apps/{app_id}/files", _files_delete)

    app.on_startup.append(_make_startup_cleanup(container_cleaner))
    return app

"""Role-scoped control-plane HTTP surface for one Agent Node."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import nullcontext
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from typing import Any, Protocol, cast

from aiohttp import web
from aiohttp.multipart import BodyPartReader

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
from core.agent_sdk.node.runner_proxy import RunnerEventStream, RunnerNotReachableError
from core.tools.entities.tool_entities import ToolInvokeMessage

logger = logging.getLogger(__name__)

_NODE_ID_KEY = web.AppKey("node_id", str)
_MANAGER_KEY = web.AppKey("container_manager", object)
_PROXY_KEY = web.AppKey("runner_proxy", object)
_FILE_STORE_FACTORY_KEY = web.AppKey("file_store_factory", object)
_ATTACHMENT_STORE_FACTORY_KEY = web.AppKey("attachment_store_factory", object)
_ATTACHMENT_STATE_STORE_KEY = web.AppKey("attachment_state_store", object)
_CONTROL_TOKEN_KEY = web.AppKey("control_token", str)
_RUNNER_TOKENS_KEY = web.AppKey("runner_tokens", object)
_APPS_ROOT_KEY = web.AppKey("apps_root", str)
_WORKSPACE_FILE_MAX_BYTES_KEY = web.AppKey("workspace_file_max_bytes", int)
_SESSION_ACTOR_KEY = web.AppKey("session_actor", object)
_SESSION_EVENT_RELAYS_KEY = web.AppKey("session_event_relays", object)
_ACTOR_TYPES = frozenset({"account", "end_user", "service_end_user"})
_ACTOR_TYPE_HEADER = "X-Dify-Actor-Type"
_ACTOR_ID_HEADER = "X-Dify-Actor-Id"
_FLASK_APP_KEY = web.AppKey("flask_app", object)
_RECREATE_DRAIN_TIMEOUT_SECONDS = 5.0
_JSON_BODY_SIZE_MULTIPLIER = 6
_REQUEST_BODY_MARGIN_BYTES = 64 * 1024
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
        expected_data_path: str | None = None,
    ) -> str | None: ...
    async def data_path(self, key: RuntimeInstanceKey, *, instance_id: str, generation: int) -> str | None: ...


class _RunnerProxyLike(Protocol):
    async def open_run(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> RunnerEventStream: ...
    async def open_events(self, key: RuntimeInstanceKey, session_id: str) -> RunnerEventStream: ...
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


class _ContainerCleaner(Protocol):
    async def remove_labelled(self) -> list[str]: ...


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


def _runner_tokens(app: web.Application) -> Any:
    return cast(Any, app[_RUNNER_TOKENS_KEY])


def _runner_token_path(path: str) -> bool:
    """Only the two container→Node outbound internal paths use runner-token auth."""
    return path.endswith("/internal/completions") or path.endswith("/internal/tool-call")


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
    if runtime_env is not None and (
        not isinstance(runtime_env, dict)
        or not all(isinstance(key, str) and isinstance(value, str) for key, value in runtime_env.items())
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
    normalized_env = dict(runtime_env) if runtime_env else None
    if normalized_env and any(_is_forbidden_runtime_env(name) for name in normalized_env):
        raise web.HTTPBadRequest(text=json.dumps({"code": "forbidden_runtime_env"}), content_type="application/json")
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
    if data_path is None:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_lifecycle_body"}), content_type="application/json")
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


async def _destroy(request: web.Request) -> web.Response:
    key = _key(request)
    instance_id, generation, data_path, _ = await _lifecycle_body(request, require_path=True)
    manager = _manager(request.app)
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
        "attachments": attachments,
        "claim_id": claim.claim_id if claim else None,
    }
    _record_session_actor(request.app, key, session_id, body)
    try:
        result = await _proxy(request.app).inject_message(key, session_id, runner_body)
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


def _resolve_tenant_id_from_app(app_id: str) -> str | None:
    """Re-derive the owning tenant from the trusted ``apps`` row (never trust payload)."""
    from sqlalchemy import select

    from core.db.session_factory import session_factory
    from models import App

    with session_factory.create_session() as session:
        return session.scalar(select(App.tenant_id).where(App.id == app_id))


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


def _tool_result_text(messages: list[Any]) -> dict[str, Any]:
    """Map a consumed ``ToolInvokeMessage`` sequence to the SDK ``{"content":[...]}`` shape.

    Text/JSON become ``text`` content; blob, file and variable messages degrade to
    explicit markers so a non-text-rich tool still returns a usable artifact name.
    """
    content: list[dict[str, str]] = []
    for message in messages:
        if message.type == ToolInvokeMessage.MessageType.TEXT:
            content.append({"type": "text", "text": message.message.text})
        elif message.type == ToolInvokeMessage.MessageType.JSON:
            content.append(
                {"type": "text", "text": json.dumps(message.message.json_object, ensure_ascii=False, default=str)}
            )
        elif message.type == ToolInvokeMessage.MessageType.BLOB:
            content.append({"type": "text", "text": "blob marker (binary payload returned)"})
        elif message.type == ToolInvokeMessage.MessageType.BLOB_CHUNK:
            content.append({"type": "text", "text": f"blob chunk marker (id={message.message.id})"})
        elif message.type == ToolInvokeMessage.MessageType.FILE:
            content.append({"type": "text", "text": str(message.message)})
        elif message.type == ToolInvokeMessage.MessageType.VARIABLE:
            content.append(
                {"type": "text", "text": f"{message.message.variable_name}: {message.message.variable_value}"}
            )
    if not content:
        content.append({"type": "text", "text": "(tool returned no textual output)"})
    return {"content": content}


def _delete_login_run_binding(
    app: web.Application,
    tenant_id: str,
    key: RuntimeInstanceKey,
    *,
    session_id: str | None,
) -> None:
    """Release a run-binding key after a login tool call has settled (D3).

    Ownership binding is re-checked: the session id is only trusted when the
    recorded actor confirms it, and only its own (tenant, session) key is deleted.
    Deletion is best-effort — a crash leaves the key to the write-side TTL.
    """
    from core.tools.utils.login_forward_store import delete_run_binding

    if not isinstance(session_id, str) or not session_id:
        return
    if _session_actor(app, key, session_id) is None:
        return
    try:
        delete_run_binding(tenant_id, session_id)
    except Exception:
        logger.warning("login-state run-binding delete failed for session %s", session_id, exc_info=True)


def _login_forward_error_text(tool_name: str, exc: Exception, *, tool: Any = None) -> str:
    """Map a login-state tool failure to the PRD §8 user-facing wording.

    Never returns the raw exception text or a stack trace; sensitive values
    (userToken / Nonce / 平台盐) are never interpolated.

    ``tool`` 用于区分纯同域直传（``x-login-forward``，无交换）与走交换的工具：
    前者重试失败时**不存在**"重新交换"这一步，文案不能提交换。

    **因果归因**：出站层在交换失败后再撞上「跳转到名单外 / 401 / 传输失败」时，会把
    交换失败的异常挂到 ``__cause__``。此时用户真正的问题是**登录凭证换不出来**
    （ticket 失效 / 用户已登出），而不是"目标地址不在允许名单"或"目标站超时"——
    文案必须按根因给，否则用户会被引导去排查错误的方向。
    """
    from core.tools.errors import ToolSSRFError

    if isinstance(exc, ToolSSRFError):
        return f"工具 {tool_name} 的目标地址未通过 SSRF 安全检查，已拒绝访问"

    # 先看交换失败这一根因：它比表层的跳转/超时更接近用户能行动的信息。
    if _caused_by_exchange_failure(exc):
        return f"工具 {tool_name} 的登录凭证已失效，请从登录入口重新进入本站后再试"

    ctx = getattr(tool, "_login_forward_ctx", None) if tool is not None else None
    uses_exchange = bool(getattr(ctx, "exchange_url", "")) if ctx is not None else True

    message = str(exc)
    lowered = message.lower()
    if "allowlist" in lowered or "允许名单" in message or "不在允许名单" in message:
        return f"工具 {tool_name} 的目标地址不在允许名单内，已拒绝访问"
    if "重试" in message or "retries" in lowered or "retry" in lowered or "timed out" in lowered:
        if uses_exchange:
            return f"工具 {tool_name} 在重新交换登录态后仍然失败，请稍后再试"
        return f"工具 {tool_name} 请求目标站点超时，请稍后再试"
    return f"工具 {tool_name} 没有可用登录态，请从登录入口重新进入本站后再试"


def _caused_by_exchange_failure(exc: BaseException) -> bool:
    """沿 ``__cause__`` 链判断本次失败是否源于登录态交换失败。

    ``ToolSSRFError`` 与 ``ToolInvokeError`` 是平行的 ``ValueError`` 子类（无继承关系），
    交换阶段的两种失败都要认：Squid 拒绝（SSRF）与状态码/无 capture（Invoke）。
    两类的消息都带 ``exchange`` 字样，按消息判断即可覆盖。
    """
    from core.tools.errors import ToolInvokeError, ToolSSRFError

    cause = exc.__cause__
    seen = 0
    while cause is not None and seen < 5:
        if isinstance(cause, (ToolInvokeError, ToolSSRFError)):
            message = str(cause).lower()
            if "exchange" in message or "登录态交换" in str(cause):
                return True
        cause = cause.__cause__
        seen += 1
    return False


def _login_forward_spec(session, tenant_id: str, provider_id: str) -> tuple[list[LoginForwardDeclaration], dict] | None:
    """Read a Dify API tool provider's OpenAPI schema once, returning (declarations, root).

    Returns ``None`` when the provider is missing, unparseable, or carries no login
    declaration — the caller treats ``None`` as "not a login tool" (zero behavior
    change for normal tools). Parsing one schema yields both the declaration list
    and the root (for ``servers`` allowlist), avoiding a second DB read.
    """
    from sqlalchemy import select
    from yaml import safe_load

    from core.tools.utils.login_forward import parse_login_forward
    from models.tools import ApiToolProvider

    schema = session.scalar(
        select(ApiToolProvider.schema).where(
            ApiToolProvider.tenant_id == tenant_id,
            ApiToolProvider.id == provider_id,
        )
    )
    if not schema:
        return None
    try:
        root = safe_load(schema)
    except Exception:
        return None
    if not isinstance(root, dict):
        return None
    declarations = parse_login_forward(root)
    if not declarations:
        return None
    return declarations, root


def _attach_login_forward_context(
    *,
    request: web.Request,
    body: dict[str, Any],
    tool: Any,
    session,
    tenant_id: str,
    provider_id: str,
    tool_name: str,
    key: RuntimeInstanceKey,
) -> None:
    """Attach a ``LoginForwardContext`` to an ``ApiTool`` for a login-state tool call.

    Non-login tools return immediately with no mutation (验收第 9 条：未声明工具行为
    不变). For login tools this:

     1) reads the provider's OpenAPI schema once via :func:`_login_forward_spec`;
     2) verifies the calling actor from ``body["session_id"]`` + ``_session_actor``
        (never trusts the callback body; actor was recorded at message/run entry);
     3) reads the run-binding key for this (tenant, session) to recover the userToken;
     4) builds the context and attaches it as ``tool._login_forward_ctx``.

    **B2 run 归属（TRD 阶段 3 / 契约 §4.2）**：本回调路径已经过
    :func:`_authenticate_runner_outbound` middleware 明细：请求 body 必须带
    ``instance_id`` + ``generation``，middleware 用 :class:`RunnerTokenStore`
    按 ``(role, instance_id, generation)`` 三元组核对 Bearer Token；不匹配直接
    409 ``stale_runtime_instance`` 拒绝。因此本函数走到此处时，B2 归属已经成立，
    不再重复比较 run_binding 内的 instance/generation 字段（写侧也不塞，
    防止双轨真相）。仅把 codegen 之前的 generation 信息回填到 LoginForwardContext
    供审计日志使用。

    When the actor cannot be verified, or ``session_id`` is missing/empty, the
    context is left unattached and no tool mutation happens — the tool body then
    cannot decrypt/forward, which the outbound guard reports as
    ``unknown_session_actor`` / ``login_forward_denied`` at request time.
    """
    from core.tools.custom_tool.tool import ApiTool
    from core.tools.utils.login_forward import LoginForwardContext, build_allowlist
    from core.tools.utils.login_forward_store import (
        read_run_binding,
        refresh_login_states,
        refresh_run_binding,
    )

    if not isinstance(tool, ApiTool):
        return

    spec = _login_forward_spec(session, tenant_id, provider_id)
    if spec is None:
        return
    declarations, root = spec

    session_id = body.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return

    actor = _session_actor(request.app, key, session_id)
    if actor is None:
        return
    actor_type, user_id = actor

    binding = read_run_binding(tenant_id, session_id)
    if not binding or not binding.get("user_token"):
        return

    logger.info(
        "login-forward attach ok tenant_id=%s session_id=%s tool=%s token_first4=%s",
        tenant_id,
        session_id,
        tool_name,
        str(binding["user_token"])[:4],
    )
    refresh_run_binding(tenant_id, session_id)

    # 拼接交换完整地址（仅 x-login-exchange 声明时）：``servers[0].url + decl.path``。
    # 交换地址独立 SSRF 检查（B3），不进业务允许名单。
    exchange_url = ""
    exchange_method = "post"
    exchange_decl = next((d for d in declarations if getattr(d, "source", None) == "x-login-exchange"), None)
    exchange_path = getattr(exchange_decl, "path", "") if exchange_decl is not None else ""
    if exchange_path:
        servers = root.get("servers") or []
        base = ""
        if servers and isinstance(servers[0], dict):
            base = str(servers[0].get("url", "") or "")
        exchange_url = base.rstrip("/") + "/" + exchange_path.lstrip("/") if base else ""
        exchange_method = getattr(exchange_decl, "method", "post") or "post"

    runner_instance_id = body.get("instance_id")
    runner_generation = body.get("generation")
    forward_decl = next((d for d in declarations if d.source == "x-login-forward"), None)

    # 决策 7 最小加法: run_binding.value.source == "trigger_login_binding" 时把
    # ``LoginForwardContext.user_id`` 改为 ``trigger:{trigger_id}`` — Redis key 与 AAD
    # 都随之切换到触发器命名空间。service-api M3 (TRD service-api §7) 追加
    # ``service_api_login_binding`` 分支 → ``service_api:{app_id}:{session_id}``
    # (两段都取自 value, 不回查请求)。默认路径 (web 用户 run_binding 无 source) 完全不变。
    # 防御性兜底: source 检测失败 (无 source / 关键字段缺失 / source 是其他字符串)
    # → 仍走带 actor user_id 的既有路径, 行为与改造前一致。
    effective_user_id = user_id
    offline_namespace = False
    source = binding.get("source")
    if source == "trigger_login_binding":
        trigger_id_value = binding.get("trigger_id")
        if isinstance(trigger_id_value, str) and trigger_id_value:
            effective_user_id = f"trigger:{trigger_id_value}"
            offline_namespace = True
        else:
            logger.warning(
                "login-forward trigger binding missing trigger_id tenant_id=%s session_id=%s; fallback to actor user",
                tenant_id,
                session_id,
            )
    elif source == "service_api_login_binding":
        app_id_value = binding.get("app_id")
        session_id_value = binding.get("session_id")
        if isinstance(app_id_value, str) and app_id_value and isinstance(session_id_value, str) and session_id_value:
            effective_user_id = f"service_api:{app_id_value}:{session_id_value}"
            offline_namespace = True
        else:
            logger.warning(
                "login-forward service_api binding missing app_id/session_id tenant_id=%s session_id=%s; "
                "fallback to actor user",
                tenant_id,
                session_id,
            )

    # M3: 续 run_binding 时同步续脱机命名空间下全部 login_state 键 (trigger / service_api
    # 源才续; web 用户路径行为不变)。
    if offline_namespace:
        refresh_login_states(tenant_id, effective_user_id)

    tool._login_forward_ctx = LoginForwardContext(
        tenant_id=tenant_id,
        user_id=effective_user_id,
        actor_type=actor_type,
        session_id=session_id,
        user_token=binding["user_token"],
        forward_declaration=forward_decl,
        exchange_declaration=exchange_decl,
        allowlist=build_allowlist(root),
        tool_key=f"{provider_id}\x00{tool_name}",
        exchange_url=exchange_url,
        exchange_method=exchange_method,
        # B2 归属已由 middleware 核对；这里只是回填审计痕迹。
        runner_instance_id=runner_instance_id if isinstance(runner_instance_id, str) else "",
        runner_generation=runner_generation if isinstance(runner_generation, int) else 0,
    )


async def _tool_call(request: web.Request) -> web.Response:
    """Execute one Dify tool on behalf of a container's ``@tool`` handler.

    The container forwards the descriptor + call args (no ``tenant_id`` — the
    owning tenant is re-derived from the trusted ``apps`` row here). The tool is
    resolved via ``get_agent_tool_runtime`` and invoked in a thread so the Node's
    asyncio loop never blocks on a synchronous Dify tool body.
    """
    from core.app.entities.app_invoke_entities import InvokeFrom
    from core.db.session_factory import session_factory
    from core.tools.entities.agent_tool_entity import AgentToolEntity
    from core.tools.entities.tool_entities import ToolProviderType
    from core.tools.tool_manager import ToolManager

    key = _key(request)
    tenant_id = _resolve_tenant_id_from_app(key.app_id)
    if tenant_id is None:
        raise web.HTTPConflict(text=json.dumps({"code": "stale_runtime_instance"}), content_type="application/json")

    body = await request.json()
    provider_type = body.get("provider_type")
    provider_id = body.get("provider_id")
    tool_name = body.get("tool_name")
    credential_ref_id = body.get("credential_ref_id")
    tool_parameters = body.get("tool_parameters")
    if not all(isinstance(value, str) and value for value in (provider_type, provider_id, tool_name)) or not isinstance(
        tool_parameters, dict
    ):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_tool_call"}), content_type="application/json")

    if provider_type == "DATASET_RETRIEVAL":
        return await _knowledge_retrieval_call(request, tenant_id, key, body, tool_parameters)

    try:
        agent_tool = AgentToolEntity(
            provider_type=ToolProviderType(provider_type),
            provider_id=provider_id,
            tool_name=tool_name,
            tool_parameters={},
            credential_id=credential_ref_id,
        )
    except ValueError:
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_provider_type"}), content_type="application/json")

    def _execute() -> dict[str, Any]:
        with session_factory.create_session() as session:
            tool = ToolManager.get_agent_tool_runtime(
                tenant_id=tenant_id,
                app_id=key.app_id,
                agent_tool=agent_tool,
                user_id=None,
                invoke_from=InvokeFrom.DEBUGGER,
            )
            _attach_login_forward_context(
                request=request,
                body=body,
                tool=tool,
                session=session,
                tenant_id=tenant_id,
                provider_id=provider_id,
                tool_name=tool_name,
                key=key,
            )
            is_login_tool = getattr(tool, "_login_forward_ctx", None) is not None
            try:
                messages: list[Any] = []
                for message in tool.invoke(
                    session=session,
                    user_id="",
                    tool_parameters=tool_parameters,
                    app_id=key.app_id,
                ):
                    messages.append(message)
            except Exception as exc:
                if is_login_tool:
                    # 诊断用：真实异常只进服务端日志，不返回给模型/用户。
                    logger.warning(
                        "login-forward tool failed tool=%s type=%s detail=%s",
                        tool_name,
                        type(exc).__name__,
                        exc,
                        exc_info=True,
                    )
                    return {
                        "content": [{"type": "text", "text": _login_forward_error_text(tool_name, exc, tool=tool)}],
                        "is_error": True,
                    }
                raise
        return _tool_result_text(messages)

    try:
        result = await asyncio.to_thread(_execute)
    except Exception as exc:
        logger.warning("dify tool execution failed (%s/%s/%s): %s", provider_type, provider_id, tool_name, exc)
        return web.json_response(
            {"content": [{"type": "text", "text": f"tool execution failed: {exc}"}], "is_error": True}
        )
    return web.json_response(result)


async def _knowledge_retrieval_call(
    request: web.Request,
    tenant_id: str,
    key: RuntimeInstanceKey,
    body: dict[str, Any],
    tool_parameters: dict[str, Any],
) -> web.Response:
    """Execute a ``DATASET_RETRIEVAL`` tool call via ``InnerKnowledgeRetrievalService``.

    The container forwards the fully-serialized set configs (``sets``) plus the
    model-chosen ``set_name``/``query``. Here the set config is resolved by name,
    the request contract is assembled, and the in-process service is invoked in a
    thread (it may run embedding/reranking calls synchronously).

    The ``caller`` identity is derived from the session's real requesting actor
    (dify-main semantics: ``user_id`` is the requesting Account.id / EndUser.id,
    never the app owner). The actor was recorded at message/run entry from the
    trusted ``actor_type``/``actor_id`` fields forwarded by the container; it is
    never read from an untrusted tool-call payload.
    """
    from services.entities.knowledge_retrieval_inner import (
        InnerKnowledgeRetrieveCaller,
        InnerKnowledgeRetrieveMetadataFilteringConfig,
        InnerKnowledgeRetrieveRequest,
        InnerKnowledgeRetrieveRetrievalConfig,
    )
    from services.knowledge_retrieval_inner_service import InnerKnowledgeRetrievalService

    set_name = tool_parameters.get("set_name")
    query = tool_parameters.get("query")
    sets = body.get("sets") if isinstance(body.get("sets"), list) else []

    knowledge_set = next((s for s in sets if isinstance(s, dict) and s.get("name") == set_name), None)
    if knowledge_set is None or not isinstance(query, str) or not query.strip():
        logger.warning(
            "knowledge retrieval 400 unknown_knowledge_set: set_name=%r query=%r set_names=%s",
            set_name,
            query,
            [s.get("name") for s in sets if isinstance(s, dict)],
        )
        raise web.HTTPBadRequest(text=json.dumps({"code": "unknown_knowledge_set"}), content_type="application/json")

    dataset_ids = [str(dataset.get("id")) for dataset in knowledge_set.get("datasets", []) if isinstance(dataset, dict)]
    if not dataset_ids:
        logger.warning(
            "knowledge retrieval 400 empty_knowledge_set: set=%r datasets=%s",
            set_name,
            knowledge_set.get("datasets"),
        )
        raise web.HTTPBadRequest(text=json.dumps({"code": "empty_knowledge_set"}), content_type="application/json")

    serialized_retrieval = knowledge_set.get("retrieval") or {}

    session_id = body.get("session_id")
    actor = _session_actor(request.app, key, session_id) if isinstance(session_id, str) else None
    if actor is None:
        logger.warning(
            "knowledge retrieval 400 unknown_session_actor: session_id=%r key=%s/%s",
            session_id,
            key.app_id,
            key.role,
        )
        raise web.HTTPBadRequest(text=json.dumps({"code": "unknown_session_actor"}), content_type="application/json")
    actor_type, user_id = actor
    from core.app.entities.app_invoke_entities import InvokeFrom

    user_from = "account" if actor_type == "account" else "end-user"
    invoke_from = InvokeFrom.DEBUGGER if user_from == "account" else InvokeFrom.SERVICE_API

    def _build_request() -> InnerKnowledgeRetrieveRequest:
        return InnerKnowledgeRetrieveRequest(
            caller=InnerKnowledgeRetrieveCaller(
                tenant_id=tenant_id,
                user_id=user_id,
                app_id=key.app_id,
                user_from=user_from,
                invoke_from=invoke_from,
            ),
            dataset_ids=dataset_ids,
            query=query,
            retrieval=InnerKnowledgeRetrieveRetrievalConfig.model_validate(serialized_retrieval),
            metadata_filtering=InnerKnowledgeRetrieveMetadataFilteringConfig.model_validate(
                knowledge_set.get("metadata_filtering") or {}
            ),
        )

    def _execute() -> dict[str, Any]:
        from core.db.session_factory import session_factory

        retrieval_request = _build_request()
        flask_app = request.app[_FLASK_APP_KEY]
        with flask_app.app_context() if flask_app is not None else nullcontext():
            with session_factory.create_session() as session:
                response = InnerKnowledgeRetrievalService().retrieve(retrieval_request, session=session)
        result_text = _knowledge_result_text(set_name, query, response.results)
        logger.info(
            "knowledge retrieval set=%s query=%r -> %d result(s)",
            set_name,
            query,
            len(response.results),
        )
        return result_text

    try:
        result = await asyncio.to_thread(_execute)
    except Exception as exc:
        logger.warning("knowledge retrieval failed (%s): %s", set_name, exc)
        return web.json_response(
            {"content": [{"type": "text", "text": f"knowledge retrieval failed: {exc}"}], "is_error": True}
        )
    return web.json_response(result)


def _knowledge_result_text(set_name: str, query: str, results: list[Any]) -> dict[str, Any]:
    """Format workflow ``Source`` items into model-visible text (mirrors dify-main).

    Empty results yield the explicit "no results" marker; otherwise a numbered list
    of ``Title / Dataset / Document / Score / Content`` per item, truncated to a
    bounded content length so a large retrieval cannot overflow the observation.
    """
    if not results:
        return {"content": [{"type": "text", "text": "No relevant knowledge base results were found."}]}

    lines = [
        f"Knowledge retrieval results for set '{set_name}':",
        f"Query: {query}",
        "Results:",
    ]
    for index, source in enumerate(results, start=1):
        metadata = getattr(source, "metadata", None)
        dataset_name = getattr(metadata, "dataset_name", "") if metadata is not None else ""
        document_name = getattr(metadata, "document_name", "") if metadata is not None else ""
        score = getattr(metadata, "score", 0.0) if metadata is not None else 0.0
        title = getattr(source, "title", "") or document_name
        content = getattr(source, "content", None) or ""
        if len(content) > 2000:
            content = content[:2000] + "..."
        lines.append(f"{index}. Title: {title}")
        lines.append(f"   Dataset: {dataset_name}")
        lines.append(f"   Document: {document_name}")
        lines.append(f"   Score: {score:.4f}")
        lines.append(f"   Content: {content}")

    text = "\n".join(lines)
    if len(text) > 12000:
        text = text[:12000] + "..."
    return {"content": [{"type": "text", "text": text}]}


async def _runs(request: web.Request) -> web.StreamResponse:
    """Eagerly open and relay one finite Runner Run stream."""
    key, session_id = _key(request), request.match_info["session_id"]
    body = await request.json()
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text=json.dumps({"code": "invalid_request"}), content_type="application/json")
    _record_session_actor(request.app, key, session_id, body)
    try:
        stream = await _proxy(request.app).open_run(key, session_id, body)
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
            # Fixed user_query prompts are embedded here, before the Runner's
            # eager budget starts, so the retrieval call reads Redis.
            from core.rag.embedding.query_embedding_warmup import warm_app_user_query_embeddings

            await asyncio.to_thread(warm_app_user_query_embeddings, key.app_id)
            stream = await _proxy(request.app).open_events(key, session_id)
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
    except RunnerNotReachableError:
        return _container_gone_response()
    except aiohttp.ClientResponseError as exc:
        if exc.status == 409 and body.get("run_id") is not None:
            return web.json_response({"code": "run_not_active"}, status=409)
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
    except RunnerNotReachableError:
        return web.json_response([])


async def _session_messages(request: web.Request) -> web.Response:
    key, session_id = _key(request), request.match_info["session_id"]
    try:
        return web.json_response(await _proxy(request.app).get_messages(key, session_id))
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
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]
    file = await _workspace_call(request, lambda store: store.read_file(path, max_bytes=max_bytes))
    return web.json_response(_file_json(file))


async def _workspace_file_raw(request: web.Request) -> web.Response:
    path = _workspace_path(request.query.get("path"))
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]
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
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]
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
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]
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
    max_bytes = request.app[_WORKSPACE_FILE_MAX_BYTES_KEY]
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
    workspace_file_max_bytes: int = 15 * 1024 * 1024,
    container_cleaner: _ContainerCleaner | None = None,
    attachment_store_factory: Callable[[RuntimeInstanceKey, str, AttachmentScope], _AttachmentStoreLike] | None = None,
    attachment_state_store: object | None = None,
    control_token: str,
    runner_tokens: object,
    flask_app: object | None = None,
) -> web.Application:
    if not control_token:
        raise ValueError("control_token is required")
    if workspace_file_max_bytes < 1:
        raise ValueError("workspace_file_max_bytes must be positive")
    client_max_size = workspace_file_max_bytes * _JSON_BODY_SIZE_MULTIPLIER + _REQUEST_BODY_MARGIN_BYTES
    app = web.Application(
        client_max_size=client_max_size,
        middlewares=[_authenticate_control_plane, _authenticate_runner_outbound],
    )
    app[_NODE_ID_KEY] = node_id
    app[_MANAGER_KEY] = container_manager
    app[_PROXY_KEY] = runner_proxy
    app[_FILE_STORE_FACTORY_KEY] = file_store_factory
    app[_WORKSPACE_FILE_MAX_BYTES_KEY] = workspace_file_max_bytes
    if attachment_store_factory is not None:
        app[_ATTACHMENT_STORE_FACTORY_KEY] = attachment_store_factory
    if attachment_state_store is not None:
        app[_ATTACHMENT_STATE_STORE_KEY] = attachment_state_store
    app[_CONTROL_TOKEN_KEY] = control_token
    app[_RUNNER_TOKENS_KEY] = runner_tokens
    app[_APPS_ROOT_KEY] = apps_root
    app[_SESSION_ACTOR_KEY] = {}
    app[_SESSION_EVENT_RELAYS_KEY] = {}
    app[_FLASK_APP_KEY] = flask_app

    app.router.add_get("/health", _health)
    prefix = "/nodes/apps/{app_id}/roles/{runtime_role}"
    app.router.add_post(f"{prefix}/ensure", _ensure)
    app.router.add_post(f"{prefix}/destroy", _destroy)
    app.router.add_post(f"{prefix}/recreate", _recreate)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/messages", _messages)
    app.router.add_post(f"{prefix}/sessions/{{session_id}}/runs", _runs)
    app.router.add_post(f"{prefix}/internal/completions", _completion)
    app.router.add_post(f"{prefix}/internal/tool-call", _tool_call)
    app.router.add_get(f"{prefix}/sessions/{{session_id}}/events", _events)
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

    app.on_startup.append(_make_startup_cleanup(container_cleaner))
    return app

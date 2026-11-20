"""Logical-node management console surface (agent-node-logical-binding B3).

Mounted under ``/console/api/agent-nodes/mgmt*`` — same prefix family as the
internal Node → console endpoints in ``agent_nodes.py`` (``/register``,
``/bindings/*``), different auth principal and no route overlap.

Authentication: console login + **system admin only**. The system admin is the
account created at first-time setup, which holds the workspace OWNER role; the
module-local ``workspace_owner_required`` decorator enforces owner-only access
(no RBAC short-circuit). Scope is cross-workspace by design (全量节点管理).

Success responses go through ``dump_response`` / ``ResponseModel``; failures
raise the agent domain ``BaseHTTPException`` subclasses registered in
``controllers/console/agent/error.py``:

- ``NodeIdConflictError``      → ``node_id_conflict`` (409)
- ``NodeNotFoundError``        → ``node_not_found`` (404)
- ``NodeStillBoundError``      → ``node_still_bound`` (409)
- ``NodeOwnsAppBindingsError`` → ``node_owns_app_bindings`` (409)
- ``NodeNotBoundError``        → ``node_not_bound`` (400)
- ``BindingConflictError``     → ``binding_conflict`` (409)
- dead bind-target heartbeat   → ``physical_node_unavailable`` (409)
- malformed payload            → ``invalid_node_request`` (400)
"""

from __future__ import annotations

import logging
import re
from functools import wraps
from typing import Any, NoReturn

from flask import request
from flask_restx import Resource
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import Forbidden

logger = logging.getLogger(__name__)

from controllers.common.schema import register_response_schema_models
from controllers.console import console_ns
from controllers.console.agent.error import (
    BackupInProgressHTTPError,
    BackupNotEnabledHTTPError,
    BackupTooLargeHTTPError,
    BindingConflictHTTPError,
    ContainerRunningHTTPError,
    InvalidAppBindingHTTPError,
    InvalidNodeRequestHTTPError,
    InvalidSnapshotKeyHTTPError,
    NodeBackupFailedHTTPError,
    NodeIdConflictHTTPError,
    NodeMgmtNotFoundHTTPError,
    NodeNotBoundHTTPError,
    NodeOwnsAppBindingsHTTPError,
    NodeStillBoundHTTPError,
    NodeWipingHTTPError,
    PhysicalNodeUnavailableHTTPError,
    RestoreInProgressHTTPError,
    SnapshotNotFoundHTTPError,
)
from controllers.console.wraps import (
    account_initialization_required,
    setup_required,
    with_current_user,
)
from core.agent_sdk.adapters.redis_node_instance_index import RedisNodeInstanceIndex
from core.agent_sdk.adapters.redis_runtime_state import NodeResource, RedisRuntimeState
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.login import login_required
from models import Account
from models.account import TenantAccountRole
from models.agent_app_instance import AgentAppNodeBinding, Node
from services.agent_node_management_service import (
    BindingConflictError,
    NodeIdConflictError,
    NodeNotBoundError,
    NodeNotFoundError,
    NodeOwnsAppBindingsError,
    NodeStillBoundError,
    NodeWipingError,
    bind_node,
    create_node,
    delete_node,
    list_node_apps,
    list_nodes,
    set_node_deployment_enabled,
    set_node_offline,
    set_node_online,
    unbind_node,
    update_node,
)
from services.agent_workspace_backup_service import (
    BackupInProgressError,
    BackupNotEnabledError,
    BackupTooLargeError,
    ContainerRunningError,
    InvalidAppBindingError,
    InvalidSnapshotKeyError,
    NodeBackupFailedError,
    RestoreInProgressError,
    SnapshotNotFoundError,
    backup_progress,
    latest_backup_summary,
)
from services.agent_workspace_backup_service import (
    backup_node as backup_node_workspace,
)
from services.agent_workspace_backup_service import (
    list_snapshots as list_backup_snapshots,
)
from services.agent_workspace_backup_service import (
    restore_snapshot as request_backup_restore,
)


def workspace_owner_required(f):
    """Owner-only gate: the first-time-setup system admin holds the OWNER role.

    Deliberately stricter than ``controllers.console.wraps.is_admin_or_owner_required``:
    that wrapper accepts OWNER or ADMIN and short-circuits to allowed when RBAC is
    disabled. Node management is a platform-level surface (cross-workspace 全量节点
    管理), so only the owner role passes, regardless of RBAC mode.
    """

    @wraps(f)
    def decorated(*args, **kwargs):
        from libs.login import current_user

        user = current_user._get_current_object()
        if not isinstance(user, Account) or user.role != TenantAccountRole.OWNER:
            raise Forbidden()
        return f(*args, **kwargs)

    return decorated


# ─────────────── payload validators ───────────────


def _parse_display_name(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 255:
        raise ValueError("invalid_node_request")
    stripped = value.strip()
    return stripped or None


def _parse_allowed_tenants(value: Any) -> str:
    """Accept a comma-separated string or a list of tenant ids; '' = all tenants.

    Empty segments are dropped after strip ("" and "a,,b" normalize like []→''
    here). The frontend create/edit dialogs submit a trimmed string, so an explicit
    empty string — the natural way to widen a node back to all tenants — must not 400.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        tenants = [item.strip() for item in value.split(",")]
    elif isinstance(value, list):
        if any(not isinstance(item, str) for item in value):
            raise ValueError("invalid_node_request")
        tenants = [item.strip() for item in value]
    else:
        raise ValueError("invalid_node_request")
    tenants = [item for item in tenants if item]
    if len(",".join(tenants)) > 1024:
        raise ValueError("invalid_node_request")
    return ",".join(dict.fromkeys(tenants))


def _parse_max_apps(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError("invalid_node_request")
    return value


def _parse_required_id(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 255:
        raise ValueError("invalid_node_request")
    return value.strip()


# Logical node ids ride route paths, so '/'-bearing ids would be unaddressable and
# the literal 'physical' would split-brain against the static /mgmt/physical pool
# route (GET = pool, PATCH/DELETE = that node). Only for node creation — generic
# identifiers (physical_node_id / internal_url) keep the looser check above.
_NODE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
_RESERVED_NODE_IDS = frozenset({"physical"})


def _parse_logical_node_id(value: Any) -> str:
    node_id = _parse_required_id(value)
    if not _NODE_ID_PATTERN.match(node_id) or node_id in _RESERVED_NODE_IDS:
        raise ValueError("invalid_node_request")
    return node_id


def _parse_runtime_role(value: Any) -> RuntimeRole:
    """runtime_role ∈ {preview, published}（备份面 0-契约 §1 key 空间两态隔离）。"""
    try:
        return RuntimeRole(value)
    except ValueError:
        raise ValueError("invalid_node_request") from None


def _parse_snapshot_key_field(value: Any) -> str:
    """Body-level shape check only; the cross-app/role prefix rule lives in the service."""
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        raise ValueError("invalid_node_request")
    return value.strip()


class NodeCreatePayloadValidator:
    """Payload guard for ``POST /agent-nodes/mgmt``; kept dependency-free."""

    @staticmethod
    def parse(body: Any) -> tuple[str, str | None, str, int | None]:
        if not isinstance(body, dict):
            raise ValueError("invalid_node_request")
        return (
            _parse_logical_node_id(body.get("node_id")),
            _parse_display_name(body.get("display_name")),
            _parse_allowed_tenants(body.get("allowed_tenants")),
            _parse_max_apps(body.get("max_apps")),
        )


class NodeUpdatePayloadValidator:
    """Payload guard for ``PATCH /agent-nodes/mgmt/{node_id}`` — partial updates.

    ``node_id`` is immutable after creation; its presence in the body is rejected.
    Returns only the keys the caller provided.
    """

    @staticmethod
    def parse(body: Any) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("invalid_node_request")
        if "node_id" in body:
            raise ValueError("invalid_node_request")
        fields: dict[str, Any] = {}
        if "display_name" in body:
            fields["display_name"] = _parse_display_name(body["display_name"])
        if "allowed_tenants" in body:
            fields["allowed_tenants"] = _parse_allowed_tenants(body["allowed_tenants"])
        if "max_apps" in body:
            fields["max_apps"] = _parse_max_apps(body["max_apps"])
        return fields


class NodeBindPayloadValidator:
    """Payload guard for ``POST /agent-nodes/mgmt/{node_id}/bind``."""

    @staticmethod
    def parse(body: Any) -> tuple[str, str]:
        if not isinstance(body, dict):
            raise ValueError("invalid_node_request")
        return (
            _parse_required_id(body.get("physical_node_id")),
            _parse_required_id(body.get("internal_url")),
        )


# ─────────────── response models & view builders ───────────────


class LogicalNodeView(ResponseModel):
    """One logical node on the management surface (cross-workspace, admin-only)."""

    node_id: str
    display_name: str
    allowed_tenants: str
    max_apps: int | None
    deployment_enabled: bool
    service_state: str
    status: str
    physical_node_id: str | None
    internal_url: str | None
    heartbeat_alive: bool
    disk_free_gb: float | None
    disk_free_pct: float | None
    app_count: int


class LogicalNodeListResponse(ResponseModel):
    nodes: list[LogicalNodeView]


class PhysicalNodeView(ResponseModel):
    """One alive, unbound real node (resource pool). No business config leaked."""

    physical_node_id: str
    internal_url: str | None
    heartbeat_alive: bool
    disk_free_gb: float | None
    disk_free_pct: float | None
    cpu_pct: float | None
    mem_pct: float | None


class PhysicalNodeListResponse(ResponseModel):
    physical_nodes: list[PhysicalNodeView]


class PhysicalNodeWipeStatus(ResponseModel):
    """One physical node's live wipe status (Redis-bridged from the node)."""

    running: bool = False
    removed_dirs: int = 0
    total_dirs: int = 0
    removed_containers: int = 0


class NodeAppItem(ResponseModel):
    app_id: str
    name: str | None


class NodeAppsResponse(ResponseModel):
    apps: list[NodeAppItem]


# ───── agent-workspace-backup (B2): 快照列表 / 恢复 / 节点级备份 ─────


class BackupSnapshotItem(ResponseModel):
    """One cold snapshot of a (node, app, role) prefix; ``time`` from the key stamp."""

    snapshot_key: str
    time: str
    size_bytes: int


class BackupSnapshotListResponse(ResponseModel):
    enabled: bool
    snapshots: list[BackupSnapshotItem]


class BackupLatestItem(ResponseModel):
    """Node-level latest snapshot aggregate (决策 D4 §3.4)."""

    time: str
    count: int


class BackupLatestResponse(ResponseModel):
    enabled: bool
    latest: BackupLatestItem | None = None


class BackupProgressItem(ResponseModel):
    app_id: str
    role: str
    phase: str | None = None
    done_bytes: int = 0
    total_bytes: int = 0


class BackupProgressRun(ResponseModel):
    done_count: int
    total_count: int
    phase: str


class BackupProgressResponse(ResponseModel):
    run: BackupProgressRun | None = None
    items: list[BackupProgressItem] = []


class BackupRestoreResponse(ResponseModel):
    restored: bool


class NodeBackupResultItem(ResponseModel):
    """One fan-out outcome: success carries the snapshot triple, failure the mapped code."""

    app_id: str
    runtime_role: str
    snapshot_key: str | None = None
    size_bytes: int | None = None
    time: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class NodeBackupResponse(ResponseModel):
    results: list[NodeBackupResultItem]


register_response_schema_models(
    console_ns,
    LogicalNodeView,
    LogicalNodeListResponse,
    PhysicalNodeView,
    PhysicalNodeListResponse,
    PhysicalNodeWipeStatus,
    NodeAppItem,
    NodeAppsResponse,
    BackupSnapshotItem,
    BackupSnapshotListResponse,
    BackupLatestItem,
    BackupLatestResponse,
    BackupRestoreResponse,
    BackupProgressItem,
    BackupProgressRun,
    BackupProgressResponse,
    NodeBackupResultItem,
    NodeBackupResponse,
)

_MANAGEMENT_DOC = " cross-workspace; admin-only; internal_url visible here only."


def _app_count(session, node_id: str) -> int:
    """Bound-app count via COUNT on the binding table (no JOIN)."""
    return int(
        session.scalar(select(func.count(AgentAppNodeBinding.app_id)).where(AgentAppNodeBinding.node_id == node_id))
        or 0
    )


def _build_logical_node_view(session, node: Node, runtime: RedisRuntimeState) -> dict[str, Any]:
    """Assemble one LogicalNodeView: DB row + Redis liveness/watermark + app count."""
    resource = runtime.get_node_resource_sync(node.node_id)
    heartbeat_alive = runtime.heartbeat_alive_sync(node.node_id)
    # A freshly-bound physical still heartbeats under its physical id until its
    # next config-pull flips the key to the logical id (~30s). Fall back to the
    # physical id so the admin view reads correctly across that window; once the
    # flip lands the physical key is gone, so the logical read wins.
    if node.physical_node_id:
        if resource is None:
            resource = runtime.get_node_resource_sync(node.physical_node_id)
        if not heartbeat_alive:
            heartbeat_alive = runtime.heartbeat_alive_sync(node.physical_node_id)
    return {
        "node_id": node.node_id,
        "display_name": node.display_name or node.node_id,
        "allowed_tenants": node.allowed_tenants,
        "max_apps": node.max_apps,
        "deployment_enabled": bool(node.deployment_enabled),
        "service_state": str(node.service_state),
        "status": str(node.status),
        "physical_node_id": node.physical_node_id,
        "internal_url": node.internal_url,
        "heartbeat_alive": heartbeat_alive,
        "disk_free_gb": resource.disk_free_gb if resource is not None else None,
        "disk_free_pct": resource.disk_free_pct if resource is not None else None,
        "app_count": _app_count(session, node.node_id),
    }


def _build_physical_node_view(resource: NodeResource) -> dict[str, Any]:
    """Assemble one PhysicalNodeView from an alive member's resource snapshot."""
    return {
        "physical_node_id": resource.node_id,
        "internal_url": resource.internal_url,
        # Members returned by get_online_nodes_sync passed the heartbeat check.
        "heartbeat_alive": True,
        "disk_free_gb": resource.disk_free_gb,
        "disk_free_pct": resource.disk_free_pct,
        "cpu_pct": resource.cpu_pct,
        "mem_pct": resource.mem_pct,
    }


# ─────────────── error mapping ───────────────


_MANAGEMENT_ERRORS: dict[type[Exception], type] = {
    NodeIdConflictError: NodeIdConflictHTTPError,
    NodeNotFoundError: NodeMgmtNotFoundHTTPError,
    NodeStillBoundError: NodeStillBoundHTTPError,
    NodeOwnsAppBindingsError: NodeOwnsAppBindingsHTTPError,
    NodeNotBoundError: NodeNotBoundHTTPError,
    BindingConflictError: BindingConflictHTTPError,
    NodeWipingError: NodeWipingHTTPError,
    BackupNotEnabledError: BackupNotEnabledHTTPError,
    BackupInProgressError: BackupInProgressHTTPError,
    BackupTooLargeError: BackupTooLargeHTTPError,
    RestoreInProgressError: RestoreInProgressHTTPError,
    ContainerRunningError: ContainerRunningHTTPError,
    InvalidSnapshotKeyError: InvalidSnapshotKeyHTTPError,
    SnapshotNotFoundError: SnapshotNotFoundHTTPError,
    InvalidAppBindingError: InvalidAppBindingHTTPError,
    NodeBackupFailedError: NodeBackupFailedHTTPError,
}


def _raise_http(error: Exception) -> NoReturn:
    """Translate a service-layer error into the registered console HTTP error."""
    for error_type, http_type in _MANAGEMENT_ERRORS.items():
        if isinstance(error, error_type):
            raise http_type() from error
    raise error


# ─────────────── endpoints ───────────────


@console_ns.route("/agent-nodes/mgmt")
class AgentNodeMgmtListApi(Resource):
    @console_ns.doc("list_managed_agent_nodes")
    @console_ns.doc(description="List all logical nodes with binding/Liveness/watermark/app-count." + _MANAGEMENT_DOC)
    @console_ns.response(200, "Logical nodes", console_ns.models[LogicalNodeListResponse.__name__])
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        runtime = RedisRuntimeState(redis_client)
        with session_factory.create_session() as session:
            nodes = list_nodes(session)
            views = [_build_logical_node_view(session, node, runtime) for node in nodes]
        return dump_response(LogicalNodeListResponse, {"nodes": views}), 200

    @console_ns.doc("create_logical_agent_node")
    @console_ns.doc(description="Create a logical node (unbound, offline)." + _MANAGEMENT_DOC)
    @console_ns.response(201, "Logical node created", console_ns.models[LogicalNodeView.__name__])
    @console_ns.response(400, "Invalid node request")
    @console_ns.response(409, "node_id conflict")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account):
        try:
            node_id, display_name, allowed_tenants, max_apps = NodeCreatePayloadValidator.parse(
                request.get_json(silent=True)
            )
        except ValueError as error:
            raise InvalidNodeRequestHTTPError() from error
        runtime = RedisRuntimeState(redis_client)
        with session_factory.create_session() as session:
            try:
                node = create_node(
                    session,
                    node_id=node_id,
                    display_name=display_name,
                    allowed_tenants=allowed_tenants,
                    max_apps=max_apps,
                )
            except NodeIdConflictError as error:
                _raise_http(error)
            except IntegrityError as error:
                # CR F4 backstop: two concurrent creates pass the pre-check and race
                # into flush — the second hits the node PK; map to the same 409 semantic
                # the bind endpoint already uses for its unique-index conflict.
                session.rollback()
                raise NodeIdConflictHTTPError() from error
            session.commit()
            view = _build_logical_node_view(session, node, runtime)
        return dump_response(LogicalNodeView, view), 201


@console_ns.route("/agent-nodes/mgmt/physical")
class AgentNodeMgmtPhysicalApi(Resource):
    @console_ns.doc("list_physical_node_pool")
    @console_ns.doc(
        description=(
            "Resource pool: alive members (agent:node:members with live heartbeat) that are "
            "neither a logical node id nor an already-bound physical id — i.e. real nodes "
            "waiting to be bound." + _MANAGEMENT_DOC
        )
    )
    @console_ns.response(200, "Unbound physical nodes", console_ns.models[PhysicalNodeListResponse.__name__])
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        runtime = RedisRuntimeState(redis_client)
        with session_factory.create_session() as session:
            nodes = list_nodes(session)
        known_ids = {node.node_id for node in nodes}
        known_ids |= {node.physical_node_id for node in nodes if node.physical_node_id}
        views = [
            _build_physical_node_view(resource)
            for resource in runtime.get_online_nodes_sync()
            if resource.node_id not in known_ids
        ]
        return dump_response(PhysicalNodeListResponse, {"physical_nodes": views}), 200


@console_ns.route("/agent-nodes/mgmt/physical/<string:physical_node_id>/wipe")
class AgentNodeMgmtPhysicalWipeApi(Resource):
    @console_ns.doc("wipe_unbound_physical_node")
    @console_ns.doc(
        description=(
            "Physical-local resource cleanup for an unbound resource-pool entry (清空节点应用内容): "
            "the node removes every app dir and container locally via its internal_url. Pure resource "
            "wipe — the control plane (apps/instances/snapshots/agents) is never touched. Physical "
            "node must be unbound and heartbeat-alive." + _MANAGEMENT_DOC
        )
    )
    @console_ns.response(200, "Wiped")
    @console_ns.response(400, "Physical node is currently bound")
    @console_ns.response(409, "Physical node heartbeat unavailable")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, physical_node_id: str):
        runtime = RedisRuntimeState(redis_client)
        resource = runtime.get_node_resource_sync(physical_node_id)
        internal_url = resource.internal_url if resource is not None else None
        if not internal_url:
            raise PhysicalNodeUnavailableHTTPError()
        with session_factory.create_session() as session:
            bound = session.scalar(select(Node.physical_node_id).where(Node.physical_node_id == physical_node_id))
        if bound is not None:
            raise NodeStillBoundHTTPError()
        from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
        from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport

        result = NodeAgentClient(transport=NodeHttpTransport(), node_url=internal_url).wipe_apps_content()
        return result, 200


@console_ns.route("/agent-nodes/mgmt/physical/<string:physical_node_id>/wipe-status")
class AgentNodeMgmtPhysicalWipeStatusApi(Resource):
    @console_ns.doc("physical_node_wipe_status")
    @console_ns.doc(
        description=(
            "Live wipe-progress status of an unbound physical node, read directly from Redis "
            "(``agent:node:wipe:{physical}``, node-written). ``running=true`` while wiping; "
            "the marker is deleted by the node when the wipe completes." + _MANAGEMENT_DOC
        )
    )
    @console_ns.response(200, "Wipe status")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, physical_node_id: str):
        runtime = RedisRuntimeState(redis_client)
        status = runtime.get_node_wipe_status_sync(physical_node_id)
        payload = {"running": True, **status} if status is not None else {"running": False}
        return dump_response(PhysicalNodeWipeStatus, payload), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>")
class AgentNodeMgmtApi(Resource):
    @console_ns.doc("update_logical_agent_node")
    @console_ns.doc(description="Edit display_name / allowed_tenants / max_apps (node_id immutable)." + _MANAGEMENT_DOC)
    @console_ns.response(200, "Logical node", console_ns.models[LogicalNodeView.__name__])
    @console_ns.response(400, "Invalid node request")
    @console_ns.response(404, "Node not found")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def patch(self, current_user: Account, node_id: str):
        try:
            fields = NodeUpdatePayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            raise InvalidNodeRequestHTTPError() from error
        runtime = RedisRuntimeState(redis_client)
        with session_factory.create_session() as session:
            try:
                node = update_node(session, node_id=node_id, **fields)
            except NodeNotFoundError as error:
                _raise_http(error)
            session.commit()
            view = _build_logical_node_view(session, node, runtime)
        return dump_response(LogicalNodeView, view), 200

    @console_ns.doc("delete_logical_agent_node")
    @console_ns.doc(description="Delete a logical node — refused while bound or owning app bindings." + _MANAGEMENT_DOC)
    @console_ns.response(204, "Deleted")
    @console_ns.response(404, "Node not found")
    @console_ns.response(409, "Node still bound")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def delete(self, current_user: Account, node_id: str):
        with session_factory.create_session() as session:
            try:
                delete_node(session, node_id=node_id)
            except (NodeNotFoundError, NodeStillBoundError, NodeOwnsAppBindingsError) as error:
                _raise_http(error)
            session.commit()
        return ("", 204)


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/apps")
class AgentNodeMgmtAppsApi(Resource):
    @console_ns.doc("list_logical_node_apps")
    @console_ns.doc(description="Apps bound to this logical node (换机前端编排用，FR-6)." + _MANAGEMENT_DOC)
    @console_ns.response(200, "Bound apps", console_ns.models[NodeAppsResponse.__name__])
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, node_id: str):
        with session_factory.create_session() as session:
            apps = list_node_apps(session, node_id=node_id)
        return dump_response(NodeAppsResponse, {"apps": apps}), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/bind")
class AgentNodeMgmtBindApi(Resource):
    @console_ns.doc("bind_logical_agent_node")
    @console_ns.doc(
        description=(
            "Bind a logical node to a physical node (1:1). The target must have a live "
            "heartbeat; binding resets service_state=serving and sweeps stale instances." + _MANAGEMENT_DOC
        )
    )
    @console_ns.response(200, "Bound logical node", console_ns.models[LogicalNodeView.__name__])
    @console_ns.response(400, "Invalid node request")
    @console_ns.response(404, "Node not found")
    @console_ns.response(409, "Binding conflict / physical node unavailable")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        try:
            physical_node_id, internal_url = NodeBindPayloadValidator.parse(request.get_json(silent=True))
        except ValueError as error:
            raise InvalidNodeRequestHTTPError() from error
        runtime = RedisRuntimeState(redis_client)
        if not runtime.heartbeat_alive_sync(physical_node_id):
            raise PhysicalNodeUnavailableHTTPError()
        with session_factory.create_session() as session:
            try:
                node = bind_node(
                    session,
                    logical_node_id=node_id,
                    physical_node_id=physical_node_id,
                    internal_url=internal_url,
                    index=RedisNodeInstanceIndex(redis_client),
                )
                session.commit()
            except IntegrityError as error:
                # The unique index ``uq_nodes_physical_node_id`` is the 1:1 backstop;
                # a concurrent bind of the same physical surfaces here, not as a
                # BindingConflictError from the (non-atomic) pre-check.
                session.rollback()
                raise BindingConflictHTTPError() from error
            except (NodeNotFoundError, BindingConflictError) as error:
                _raise_http(error)
            view = _build_logical_node_view(session, node, runtime)
        return dump_response(LogicalNodeView, view), 200


class _NodeActionApi(Resource):
    _description = ""
    _doc_name = ""

    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        raise NotImplementedError

    def _run(self, node_id: str, action) -> tuple[dict[str, Any], int]:
        runtime = RedisRuntimeState(redis_client)
        with session_factory.create_session() as session:
            try:
                node = action(session, logical_node_id=node_id)
            except (NodeNotFoundError, NodeNotBoundError) as error:
                _raise_http(error)
            session.commit()
            view = _build_logical_node_view(session, node, runtime)
        return dump_response(LogicalNodeView, view), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/unbind")
class AgentNodeMgmtUnbindApi(_NodeActionApi):
    @console_ns.doc("unbind_logical_agent_node")
    @console_ns.doc(
        description="Detach the physical node; sweeps stale instances; keeps both switches." + _MANAGEMENT_DOC
    )
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        def _action(session, *, logical_node_id):
            return unbind_node(
                session,
                logical_node_id=logical_node_id,
                index=RedisNodeInstanceIndex(redis_client),
            )

        return self._run(node_id, _action)


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/offline")
class AgentNodeMgmtOfflineApi(_NodeActionApi):
    @console_ns.doc("offline_logical_agent_node")
    @console_ns.doc(description="Set service_state=offline and sweep live instances (FR-5)." + _MANAGEMENT_DOC)
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        return self._run(
            node_id,
            lambda session, *, logical_node_id: set_node_offline(
                session,
                logical_node_id=logical_node_id,
                index=RedisNodeInstanceIndex(redis_client),
            ),
        )


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/online")
class AgentNodeMgmtOnlineApi(_NodeActionApi):
    @console_ns.doc("online_logical_agent_node")
    @console_ns.doc(description="Set service_state=serving (FR-5). No sweep; binding untouched." + _MANAGEMENT_DOC)
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        return self._run(
            node_id,
            lambda session, *, logical_node_id: set_node_online(session, logical_node_id=logical_node_id),
        )


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/deployment-off")
class AgentNodeMgmtDeploymentOffApi(_NodeActionApi):
    @console_ns.doc("disable_logical_node_deployment")
    @console_ns.doc(description="Leave the placement pool (FR-4); existing apps keep running." + _MANAGEMENT_DOC)
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        return self._run(
            node_id,
            lambda session, *, logical_node_id: set_node_deployment_enabled(
                session, logical_node_id=logical_node_id, enabled=False
            ),
        )


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/deployment-on")
class AgentNodeMgmtDeploymentOnApi(_NodeActionApi):
    @console_ns.doc("enable_logical_node_deployment")
    @console_ns.doc(description="Re-enter the placement pool (FR-4)." + _MANAGEMENT_DOC)
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        return self._run(
            node_id,
            lambda session, *, logical_node_id: set_node_deployment_enabled(
                session, logical_node_id=logical_node_id, enabled=True
            ),
        )


# ─────────────── agent-workspace-backup (B2): 灾难备份管理面 ───────────────

# 跨租户边界（决策 ADR：agent-node-logical-binding-decisions / 备份继承节点管理信任模型）：
# 备份三端点与节点管理共用 `workspace_owner_required`（OWNER-only），OWNER 是 first-time-setup
# 平台级身份，本就授权跨 workspace 全量管理共享节点池。因此这里**不按租户过滤** app/node——
# `Node.allowed_tenants` 只是投放/绑定时的提示，不是备份面的授权边界。服务层已校验 app↔node
# 绑定与 snapshot key 前缀（跨 node/app/role 拒绝），无需再叠加「调用者租户 == app 租户」检查。
_BACKUP_DOC = " agent-workspace-backup; owner-only, same trust stack as node mgmt (no per-tenant filter)."


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/apps/<string:app_id>/<string:runtime_role>/backup/snapshots")
class AgentNodeBackupSnapshotsApi(Resource):
    @console_ns.doc("list_workspace_backup_snapshots")
    @console_ns.doc(
        description=(
            "List snapshots of one (node, app, role) — 账本为权威(agent_workspace_backup_snapshots),"
            "OSS 合并兜底未落账的周期快照;不要求 app 当前仍绑定." + _BACKUP_DOC
        )
    )
    @console_ns.response(200, "Snapshots", console_ns.models[BackupSnapshotListResponse.__name__])
    @console_ns.response(404, "Node not found")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, node_id: str, app_id: str, runtime_role: str):
        try:
            role = _parse_runtime_role(runtime_role)
        except ValueError as error:
            raise InvalidNodeRequestHTTPError() from error
        with session_factory.create_session() as session:
            try:
                payload = list_backup_snapshots(session, node_id=node_id, app_id=app_id, role=role.value)
            except NodeNotFoundError as error:
                _raise_http(error)
        return dump_response(BackupSnapshotListResponse, payload), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/backup/latest")
class AgentNodeBackupLatestApi(Resource):
    @console_ns.doc("latest_workspace_backup_summary")
    @console_ns.doc(
        description=(
            "节点最近备份摘要(换机指引清单「备份」步状态): 账本聚合最新 taken_at + 份数,"
            "不依赖 OSS/当前绑定." + _BACKUP_DOC
        )
    )
    @console_ns.response(200, "Latest snapshot summary", console_ns.models[BackupLatestResponse.__name__])
    @console_ns.response(404, "Node not found")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, node_id: str):
        with session_factory.create_session() as session:
            try:
                payload = latest_backup_summary(session, node_id=node_id)
            except NodeNotFoundError as error:
                _raise_http(error)
        return dump_response(BackupLatestResponse, payload), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/backup/progress")
class AgentNodeBackupProgressApi(Resource):
    @console_ns.doc("workspace_backup_progress")
    @console_ns.doc(
        description=(
            "节点备份/恢复进度快照(A 方案): Redis run 计数 + 逐 (app, role) 字节进度,"
            "刷新页面可续; 无在途任务时 run=null items=[]." + _BACKUP_DOC
        )
    )
    @console_ns.response(200, "Backup progress", console_ns.models[BackupProgressResponse.__name__])
    @console_ns.response(404, "Node not found")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, node_id: str):
        with session_factory.create_session() as session:
            try:
                payload = backup_progress(session, node_id=node_id)
            except NodeNotFoundError as error:
                _raise_http(error)
        return dump_response(BackupProgressResponse, payload), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/apps/<string:app_id>/<string:runtime_role>/backup/restore")
class AgentNodeBackupRestoreApi(Resource):
    @console_ns.doc("restore_workspace_backup")
    @console_ns.doc(
        description=(
            "Restore one (node, app, role) from a snapshot: prefix 校验 → app 绑定 → "
            "实例 stopped(DB)→ 经 Node Agent 内网通道转发,节点错误码原样映射." + _BACKUP_DOC
        )
    )
    @console_ns.response(200, "Restored", console_ns.models[BackupRestoreResponse.__name__])
    @console_ns.response(400, "Invalid snapshot key / app binding / node not bound")
    @console_ns.response(404, "Node or snapshot not found")
    @console_ns.response(409, "Container running / restore in progress")
    @console_ns.response(503, "Backup not enabled on the node")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str, app_id: str, runtime_role: str):
        try:
            role = _parse_runtime_role(runtime_role)
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise ValueError("invalid_node_request")
            snapshot_key = _parse_snapshot_key_field(body.get("snapshot_key"))
        except ValueError as error:
            raise InvalidNodeRequestHTTPError() from error
        with session_factory.create_session() as session:
            try:
                payload = request_backup_restore(
                    session,
                    node_id=node_id,
                    app_id=app_id,
                    role=role,
                    snapshot_key=snapshot_key,
                )
            except (
                NodeNotFoundError,
                NodeNotBoundError,
                InvalidSnapshotKeyError,
                InvalidAppBindingError,
                ContainerRunningError,
                BackupNotEnabledError,
                RestoreInProgressError,
                SnapshotNotFoundError,
                NodeBackupFailedError,
            ) as error:
                _raise_http(error)
        return dump_response(BackupRestoreResponse, payload), 200


@console_ns.route("/agent-nodes/mgmt/<string:node_id>/backup")
class AgentNodeBackupApi(Resource):
    @console_ns.doc("backup_node_workspaces")
    @console_ns.doc(
        description=(
            "节点级一键备份(FR-7): 列名下应用,对每个 (app, role) fan-out 调节点快照;"
            "逐 app 汇总、单个失败不阻断其余." + _BACKUP_DOC
        )
    )
    @console_ns.response(200, "Per-app fan-out results", console_ns.models[NodeBackupResponse.__name__])
    @console_ns.response(400, "Node not bound")
    @console_ns.response(404, "Node not found")
    @setup_required
    @login_required
    @workspace_owner_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, node_id: str):
        with session_factory.create_session() as session:
            try:
                payload = backup_node_workspace(session, node_id=node_id)
                session.commit()  # 决策 D4: 成功后落快照账本行
            except IntegrityError:
                # CR #6 backstop: 唯一索引撞车(去重检查与提交之间的竞态)只丢账本行、
                # fan-out 结果照样返回——结果由节点响应组成,账本只是附带的元数据。
                session.rollback()
                logger.warning("snapshot ledger insert conflict for node %s; results returned without ledger", node_id)
            except (NodeNotFoundError, NodeNotBoundError) as error:
                _raise_http(error)
        return dump_response(NodeBackupResponse, payload), 200

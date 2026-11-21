"""Logical-node management service (agent-node-logical-binding FR-1/FR-3/FR-4/FR-5).

Sits behind the console management surface ``/console/api/agent-nodes/mgmt*``
(``controllers/console/agent/node_management.py``). All functions are
caller-transactional: the controller opens a short
``session_factory.create_session()`` and commits; these functions only mutate
the session. No JOINs — sequential point queries plus counts, per PRD AC-10.

Naming deliberately avoids the existing ``agent_node_binding_service.py``
(runtime binding resolution) and ``agent_app_node_binding_service.py``
(placement binding) modules.

The stale-instance sweep is the exact ``_invalidate_stale_instances`` reused
from ``services/agent_node_registration_service``: binding moves the sweep
from "register" to the four admin events (bind / unbind / offline /
re-register of a bound physical).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from models.agent import APP_BACKED_AGENT_SOURCES, Agent, AgentScope, AgentStatus
from models.agent_app_instance import AgentAppNodeBinding, Node, NodeStatus, ServiceState
from models.model import App
from services.agent_node_registration_service import NodeInstanceIndex, _invalidate_stale_instances
from services.agent_node_self_config import build_self_config, push_self_config_payload

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


class NodeManagementError(Exception):
    """Base class for management-plane failures mapped to HTTP errors."""


class NodeNotFoundError(NodeManagementError):
    """The logical node id does not exist."""


class NodeIdConflictError(NodeManagementError):
    """A logical node with the requested node_id already exists."""


class NodeStillBoundError(NodeManagementError):
    """Deletion refused: the node is still physically bound (physical_node_id set)."""


class NodeOwnsAppBindingsError(NodeManagementError):
    """Deletion refused: the node still owns app-level bindings (apps placed on it)."""


class NodeNotBoundError(NodeManagementError):
    """The operation requires a bound node but the logical node is unbound."""


class BindingConflictError(NodeManagementError):
    """1:1 rule violated: logical node already bound, or physical bound elsewhere."""


class NodeWipingError(NodeManagementError):
    """The physical node is currently wiping its app content; binding must wait."""


_UNSET: object = object()


def _check_node_not_wiping(physical_node_id: str) -> None:
    """Reject a bind while the physical node is wiping its apps（清空中禁止绑定）."""
    from core.agent_sdk.adapters.redis_runtime_state import RedisRuntimeState
    from extensions.ext_redis import redis_client

    if RedisRuntimeState(redis_client).get_node_wipe_status_sync(physical_node_id) is not None:
        raise NodeWipingError(f"physical node {physical_node_id} is wiping its app content")


def _get_node_or_raise(session: Session, node_id: str) -> Node:
    node = session.get(Node, node_id)
    if node is None:
        raise NodeNotFoundError(node_id)
    return node


def _get_bound_node_or_raise(session: Session, node_id: str) -> Node:
    node = _get_node_or_raise(session, node_id)
    if node.physical_node_id is None:
        raise NodeNotBoundError(node_id)
    return node


def bind_node(
    session: Session,
    *,
    logical_node_id: str,
    physical_node_id: str,
    internal_url: str,
    index: NodeInstanceIndex | None = None,
) -> Node:
    """Attach a physical node to a logical node (enforce the 1:1 rule).

    Writes the physical attachment, flips ``status`` online, resets
    ``service_state`` to serving (a fresh bind is immediately serving) and
    stamps ``last_seen``; sweeps this logical node's stale live instances in
    the same transaction — the old physical's containers are gone, so
    READY/RUNNING/STOPPED rows are stale (换机/re-bind anti-stale, FR-3).
    """
    node = _get_node_or_raise(session, logical_node_id)
    if node.physical_node_id is not None:
        raise BindingConflictError(f"logical node {logical_node_id} is already bound")
    other = session.scalar(
        select(Node).where(
            Node.physical_node_id == physical_node_id,
            Node.node_id != logical_node_id,
        )
    )
    if other is not None:
        raise BindingConflictError(f"physical node {physical_node_id} is already bound to {other.node_id}")

    # 关闸： 该物理节点正在清空应用内容时禁止绑定 —— 业务 app 的 ws 目录可能正被删,
    # 绑进来会把逻辑节点放到一个正被清底的物理机上 (409 node_wiping), 给控/前端明确的错误。
    _check_node_not_wiping(physical_node_id)

    node.physical_node_id = physical_node_id
    node.internal_url = internal_url
    node.status = NodeStatus.ONLINE
    node.service_state = ServiceState.SERVING
    node.last_seen = naive_utc_now()
    _invalidate_stale_instances(session, node_id=logical_node_id, index=index)
    _push_self_config_best_effort(node)
    return node


def unbind_node(
    session: Session,
    *,
    logical_node_id: str,
    index: NodeInstanceIndex | None = None,
) -> Node:
    """Detach the physical node; sweep stale live instances (PRD FR-3).

    ``service_state`` / ``deployment_enabled`` are preserved — they take effect
    again on the next bind (PRD state semantics).
    """
    node = _get_node_or_raise(session, logical_node_id)
    if node.physical_node_id is None:
        raise NodeNotBoundError(logical_node_id)
    old_internal_url = node.internal_url
    node.physical_node_id = None
    node.internal_url = None
    node.status = NodeStatus.OFFLINE
    node.config_dirty = False
    _invalidate_stale_instances(session, node_id=logical_node_id, index=index)
    if old_internal_url:
        # 让旧物理节点立刻回到 unbound (effective_node_id 回退 physical), 不再等周期拉取
        push_self_config_payload(old_internal_url, build_self_config(None))
    return node


def _push_self_config_best_effort(node: Node) -> None:
    """A 方案下发: 同步推完整 self-config 快照; ack 即清 ``config_dirty``。

    ``config_dirty`` 先置 1, 推送 ack 后清 0 —— 失败则保持 1, 由重试驱动按需重推
    (彻底去掉周期 config-pull)。调用方在同一事务内提交, 所以失败与否都随提交落库。
    """
    node.config_dirty = True
    if push_self_config_payload(node.internal_url or "", build_self_config(node)):
        node.config_dirty = False


def _stop_live_containers_best_effort(node: Node, session: Session) -> None:
    """A 方案下线真停: tear down every live container on this node (dirs kept).

    Best-effort and never raises — the offline decision itself is the contract;
    a single unreachable/fast container teardown is logged and left for the next
    pass. Routes through NodeAgentClient (trusted control channel), same client
    the backup path uses, so failures keep their httpx/JSON error codes.
    """
    from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
    from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport
    from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
    from models.agent_app_instance import AgentAppInstance, AppInstanceStatus

    if not node.internal_url:
        logger.warning("offline sweep skipped container teardown: node %s has no internal_url", node.node_id)
        return
    live = session.scalars(
        select(AgentAppInstance).where(
            AgentAppInstance.node_id == node.node_id,
            AgentAppInstance.status.in_(
                [
                    AppInstanceStatus.READY,
                    AppInstanceStatus.RUNNING,
                    AppInstanceStatus.INITIALIZING,
                    AppInstanceStatus.UNAVAILABLE,  # 漂移：标过旧却被重新 provision 出跑容器的叠加状态
                ]
            ),
        )
    ).all()
    if not live:
        return
    client = NodeAgentClient(transport=NodeHttpTransport(), node_url=node.internal_url)
    for instance in live:
        try:
            client.stop_instance(RuntimeInstanceKey(app_id=instance.app_id, role=instance.runtime_role))
        except Exception:
            logger.warning(
                "offline fan-out: failed to stop container for %s/%s on %s",
                instance.app_id,
                instance.runtime_role.value,
                node.node_id,
                exc_info=True,
            )


def set_node_offline(
    session: Session,
    *,
    logical_node_id: str,
    index: NodeInstanceIndex | None = None,
) -> Node:
    """Take a bound node out of service (A 方案): no new traffic + containers stopped.

    Service state flips offline and stale rows sweep UNAVAILABLE exactly as before;
    on top of that every live (app, role) container on the node is asked to stop,
    so the node becomes a truly cold maintenance target — backups taken here are
    cold snapshots by construction.
    """
    node = _get_bound_node_or_raise(session, logical_node_id)
    node.service_state = ServiceState.OFFLINE
    # 拦先于停: 先推 offline 同步给节点(中间件立刻拦新流量), 再停容器。
    _push_self_config_best_effort(node)
    # 停先于扫: _invalidate_stale_instances 会把 READY/RUNNING 标成 UNAVAILABLE，
    # 先扫再停就停不到这些在跑容器(原顺序的 bug)，先停再扫才正确。
    _stop_live_containers_best_effort(node=node, session=session)
    _invalidate_stale_instances(session, node_id=logical_node_id, index=index)
    return node


def set_node_online(session: Session, *, logical_node_id: str) -> Node:
    """Return a bound node to service (FR-5). No sweep, no other changes."""
    node = _get_bound_node_or_raise(session, logical_node_id)
    node.service_state = ServiceState.SERVING
    _push_self_config_best_effort(node)
    return node


def set_node_deployment_enabled(session: Session, *, logical_node_id: str, enabled: bool) -> Node:
    """Toggle the placement pool switch (FR-4). No sweep; existing apps keep running."""
    node = _get_bound_node_or_raise(session, logical_node_id)
    node.deployment_enabled = enabled
    return node


def create_node(
    session: Session,
    *,
    node_id: str,
    display_name: str | None = None,
    allowed_tenants: str = "",
    max_apps: int | None = None,
) -> Node:
    """Create a logical node (unbound, offline). ``node_id`` is immutable later."""
    if session.get(Node, node_id) is not None:
        raise NodeIdConflictError(node_id)
    node = Node(
        node_id=node_id,
        display_name=display_name,
        allowed_tenants=allowed_tenants,
        max_apps=max_apps,
        status=NodeStatus.OFFLINE,
    )
    session.add(node)
    session.flush()
    return node


def update_node(
    session: Session,
    *,
    node_id: str,
    display_name: str | None | object = _UNSET,
    allowed_tenants: str | object = _UNSET,
    max_apps: int | None | object = _UNSET,
) -> Node:
    """Edit business config only (display_name / allowed_tenants / max_apps).

    ``node_id`` is immutable after creation — this function never touches it.
    Absent fields (``_UNSET``) are left unchanged, giving PATCH semantics.
    """
    node = _get_node_or_raise(session, node_id)
    if display_name is not _UNSET:
        node.display_name = display_name  # type: ignore[assignment]
    if allowed_tenants is not _UNSET:
        node.allowed_tenants = allowed_tenants  # type: ignore[assignment]
    if max_apps is not _UNSET:
        node.max_apps = max_apps  # type: ignore[assignment]
    return node


def delete_node(session: Session, *, node_id: str) -> None:
    """Delete a logical node — only when unbound and owning no live app bindings."""
    node = _get_node_or_raise(session, node_id)
    if node.physical_node_id is not None:
        raise NodeStillBoundError(f"node {node_id} is still bound to {node.physical_node_id}")
    if _live_app_ids(session, set(_node_binding_app_ids(session, node_id))):
        raise NodeOwnsAppBindingsError(f"node {node_id} still owns app bindings")
    session.delete(node)


def list_nodes(session: Session) -> list[Node]:
    """All logical nodes in creation order (no pagination; node counts are small)."""
    return list(session.scalars(select(Node).order_by(Node.created_at)))


def _node_binding_app_ids(session: Session, node_id: str) -> list[str]:
    """All app_ids bound to this node, in binding creation order."""
    return list(
        session.scalars(
            select(AgentAppNodeBinding.app_id)
            .where(AgentAppNodeBinding.node_id == node_id)
            .order_by(AgentAppNodeBinding.created_at)
        )
    )


def _live_app_ids(session: Session, app_ids: set[str]) -> set[str]:
    """Filter app_ids to the live subset: app row exists + roster agent ACTIVE.

    两批 ``IN`` 查询判活(不逐条、不 JOIN): 先筛出仍存在的 app, 再筛出其中
    backing agent 仍 ACTIVE 的。归档(archived)的历史 agent 与已删 app 的残留
    binding 都不算——与 console agent 列表的口径一致。
    """
    if not app_ids:
        return set()
    existing = set(session.scalars(select(App.id).where(App.id.in_(app_ids))))
    if not existing:
        return set()
    return set(
        session.scalars(
            select(Agent.app_id).where(
                Agent.app_id.in_(existing),
                Agent.scope == AgentScope.ROSTER,
                Agent.source.in_(APP_BACKED_AGENT_SOURCES),
                Agent.status == AgentStatus.ACTIVE,
            )
        )
    )


def count_live_node_apps(session: Session, *, node_id: str) -> int:
    """Number of live agent apps currently placed on this node (应用数徽标)."""
    return len(_live_app_ids(session, set(_node_binding_app_ids(session, node_id))))


def list_node_apps(session: Session, *, node_id: str) -> list[dict[str, str | None]]:
    """Live agent apps placed on this node, in binding creation order.

    Batched ``IN`` lookups (no JOIN, no per-app point query): binding rows give
    the app_id set, the live subset (app exists + roster agent ACTIVE) is then
    resolved in two batch queries, and names in one more.
    """
    app_ids = _node_binding_app_ids(session, node_id)
    live = _live_app_ids(session, set(app_ids))
    if not live:
        return []
    names = {app.id: app.name for app in session.scalars(select(App).where(App.id.in_(live)))}
    return [{"app_id": aid, "name": names.get(aid)} for aid in app_ids if aid in live]

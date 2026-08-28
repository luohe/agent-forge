"""AgentAppInstanceService — control-plane orchestration for App instances (Task 10).

Owns the PostgreSQL lifecycle of ``agent_app_instances`` and translates it into
the Preview surface's request resolution and error codes (contract §3.3):

- ``resolve_for_request`` runs the owner chain (tenant/agent → app_id; a mismatch
  returns ``None`` so the controller answers 404), loads the instance, and — when
  the caller needs a serviceable runtime — maps ``unavailable``/offline/deleting
  to :class:`AppInstanceUnavailable` (409) and ``maintenance`` to
  :class:`AppInstanceMaintenance` (409).
- ``transition`` is a generation-fenced conditional UPDATE: a write carrying a
  superseded ``generation`` matches 0 rows and returns ``False`` (G-3), so a late
  write-back from a rebuilt container cannot clobber current state.
- ``create_instance`` / ``delete_instance`` drive the initializing→ready and
  →deleting→gone flows. Node I/O (ensure/self-check/destroy) is performed OUTSIDE
  any open DB transaction (AGENTS.md: no external I/O inside a write txn).

Data tiering (G-4): only durable binding/status/generation live here; volatile
runtime水位 lives in Redis (Task 3), cleared on delete.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import update
from sqlalchemy.orm import Session

from core.agent_sdk.exceptions import AppInstanceMaintenance, AppInstanceUnavailable
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus

# Statuses that cannot serve a message/file request and map to 409.
_UNAVAILABLE_STATUSES = frozenset(
    {AppInstanceStatus.UNAVAILABLE, AppInstanceStatus.DELETING, AppInstanceStatus.INITIALIZING}
)


@dataclass(frozen=True)
class ResolvedInstance:
    """The trusted binding a request resolves to (rebuilt from DB state)."""

    app_id: str
    tenant_id: str
    node_id: str
    status: AppInstanceStatus
    generation: int
    local_data_path: str


class _RedisStateLike(Protocol):
    def set_app_runtime(self, app_id: str, runtime: object) -> None: ...
    def clear_app_runtime(self, app_id: str) -> None: ...


class _RuntimeLike(Protocol):
    ...


class _SchedulerLike(Protocol):
    def pick_node(self) -> object: ...


class AgentAppInstanceService:
    """Lifecycle + request resolution for App container instances."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        redis_state: _RedisStateLike,
        runtime: _RuntimeLike,
        app_resolver: Callable[[str, str], str | None] | None = None,
        scheduler: _SchedulerLike | None = None,
        node_ensure: Callable[[str, str, str], None] | None = None,
        apps_root: str = "/data/agent-apps",
    ) -> None:
        self._session_factory = session_factory
        self._redis_state = redis_state
        self._runtime = runtime
        # owner-chain resolver: (tenant_id, agent_id) -> app_id | None. Injected so
        # this service does not import the roster service directly (and stays unit
        # testable); the composition root wires resolve_runtime_app.
        self._app_resolver = app_resolver or (lambda _tenant_id, _agent_id: None)
        self._scheduler = scheduler
        # node_ensure: (app_id, node_id, data_path) -> None. The Node Agent
        # ensure+self-check call, injected so it can run OUTSIDE any DB txn.
        self._node_ensure = node_ensure
        self._apps_root = apps_root.rstrip("/")

    def resolve_for_request(
        self,
        *,
        agent_id: str,
        tenant_id: str,
        require_serviceable: bool = False,
    ) -> ResolvedInstance | None:
        """Resolve the App instance for a Preview request via the owner chain.

        Returns ``None`` when the owner chain does not bind the agent to an app in
        this tenant (controller → 404). When ``require_serviceable`` is set, an
        instance that cannot serve raises the mapped 409 domain error.
        """
        app_id = self._app_resolver(tenant_id, agent_id)
        if app_id is None:
            return None

        with self._session_factory() as session:
            instance = session.query(AgentAppInstance).filter_by(app_id=app_id, tenant_id=tenant_id).one_or_none()
            if instance is None:
                return None
            resolved = _to_resolved(instance)

        if require_serviceable:
            self._require_serviceable(resolved)
        return resolved

    def _require_serviceable(self, resolved: ResolvedInstance) -> None:
        if resolved.status == AppInstanceStatus.MAINTENANCE:
            raise AppInstanceMaintenance(f"app {resolved.app_id} is in maintenance mode")
        if resolved.status in _UNAVAILABLE_STATUSES:
            raise AppInstanceUnavailable(f"app {resolved.app_id} instance is not serviceable: {resolved.status}")

    def transition(self, app_id: str, to: AppInstanceStatus, *, generation: int) -> bool:
        """Generation-fenced status UPDATE; returns False if the generation is stale.

        A stale ``generation`` (a superseded container writing back) matches 0
        rows and lands nothing (G-3).
        """
        with self._session_factory() as session:
            result = session.execute(
                update(AgentAppInstance)
                .where(AgentAppInstance.app_id == app_id, AgentAppInstance.generation == generation)
                .values(status=to)
            )
            session.commit()
            return result.rowcount == 1

    def get_instance(self, app_id: str) -> ResolvedInstance | None:
        with self._session_factory() as session:
            instance = session.query(AgentAppInstance).filter_by(app_id=app_id).one_or_none()
            return _to_resolved(instance) if instance is not None else None

    def create_instance(self, *, app_id: str, tenant_id: str) -> ResolvedInstance:
        """Pick a node, persist an ``initializing`` row, then ensure the node OUT of txn.

        On a successful Node ensure+self-check the row transitions to ``ready``;
        on failure it transitions to ``unavailable`` (the maintenance scan reaps
        it). The Node I/O never runs inside an open DB transaction.
        """
        if self._scheduler is None:
            raise RuntimeError("create_instance requires a scheduler")
        node = self._scheduler.pick_node()
        node_id = node.node_id
        data_path = f"{self._apps_root}/{app_id}"

        # 1) durable initializing row (committed before any external I/O)
        with self._session_factory() as session:
            instance = AgentAppInstance(
                app_id=app_id,
                tenant_id=tenant_id,
                node_id=node_id,
                status=AppInstanceStatus.INITIALIZING,
                generation=0,
                local_data_path=data_path,
            )
            session.add(instance)
            session.commit()
            generation = instance.generation

        # 2) Node ensure + self-check OUTSIDE the transaction
        try:
            if self._node_ensure is not None:
                self._node_ensure(app_id, node_id, data_path)
        except Exception:
            self.transition(app_id, AppInstanceStatus.UNAVAILABLE, generation=generation)
            raise

        # 3) mark ready (generation-fenced)
        self.transition(app_id, AppInstanceStatus.READY, generation=generation)
        resolved = self.get_instance(app_id)
        assert resolved is not None
        return resolved

    def delete_instance(self, *, app_id: str) -> None:
        """Mark deleting, then remove the row and clear Redis runtime state.

        Container/local-dir teardown is the caller's (Node Agent) responsibility;
        this owns the DB row and the Redis water-mark.
        """
        instance = self.get_instance(app_id)
        if instance is None:
            return
        self.transition(app_id, AppInstanceStatus.DELETING, generation=instance.generation)
        with self._session_factory() as session:
            session.query(AgentAppInstance).filter_by(app_id=app_id).delete()
            session.commit()
        self._redis_state.clear_app_runtime(app_id)

    def ensure_running(self, *, app_id: str) -> ResolvedInstance | None:
        """Cold-start helper: re-ensure the node for a stopped/ready instance.

        Returns the resolved instance, or ``None`` if the app has no instance.
        """
        instance = self.get_instance(app_id)
        if instance is None:
            return None
        try:
            if self._node_ensure is not None:
                self._node_ensure(app_id, instance.node_id, instance.local_data_path)
        except Exception:
            self.transition(app_id, AppInstanceStatus.UNAVAILABLE, generation=instance.generation)
            raise
        self.transition(app_id, AppInstanceStatus.RUNNING, generation=instance.generation)
        return self.get_instance(app_id)


def _to_resolved(instance: AgentAppInstance) -> ResolvedInstance:
    return ResolvedInstance(
        app_id=instance.app_id,
        tenant_id=instance.tenant_id,
        node_id=instance.node_id,
        status=instance.status,
        generation=instance.generation,
        local_data_path=instance.local_data_path,
    )

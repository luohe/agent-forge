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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.agent_sdk.exceptions import AppInstanceInitializing, AppInstanceMaintenance, AppInstanceUnavailable
from models.agent_app_instance import AgentAppInstance, AppInstanceStatus

# Statuses that cannot serve a message/file request and map to 409 unavailable.
# INITIALIZING is deliberately NOT here — it maps to a distinct "initializing"
# fault so the UI can show a "starting" notice rather than a failure.
_UNAVAILABLE_STATUSES = frozenset({AppInstanceStatus.UNAVAILABLE, AppInstanceStatus.DELETING})

# Statuses that mean the instance is already provisioned; create_instance treats
# them as a no-op (idempotent).
_PROVISIONED_STATUSES = frozenset({AppInstanceStatus.READY, AppInstanceStatus.RUNNING, AppInstanceStatus.STOPPED})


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


class _RuntimeLike(Protocol): ...


class _PickedNodeLike(Protocol):
    node_id: str


class _SchedulerLike(Protocol):
    def pick_node(self) -> _PickedNodeLike: ...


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
        node_recreate: Callable[[str], None] | None = None,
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
        # node_recreate: (app_id) -> None. Tears down the App's container (KEEPING
        # its persistent data dir) so the next ensure rebuilds it with fresh config
        # env. Injected (like ensure) so it runs OUTSIDE any DB txn; used by
        # refresh_config. Must not be the app-deletion path (which rmtrees data).
        self._node_recreate = node_recreate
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
        if resolved.status == AppInstanceStatus.INITIALIZING:
            raise AppInstanceInitializing(f"app {resolved.app_id} instance is still initializing")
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
        """Idempotently provision an App instance: pick node, persist row, ensure node.

        Idempotent so a Celery retry or a duplicate ``app_was_created`` signal is
        safe (the row carries ``UNIQUE(app_id)``):

        - an already-provisioned instance (ready/running/stopped) is returned
          as-is (no-op);
        - an ``initializing``/``unavailable`` row is reused and re-driven through
          node ensure (recover a half-finished or failed provision);
        - otherwise a node is picked and an ``initializing`` row is inserted,
          with an ``IntegrityError`` fallback for the concurrent-insert race.

        On a successful Node ensure+self-check the row transitions to ``ready``;
        on failure it transitions to ``unavailable``. Node I/O never runs inside
        an open DB transaction.
        """
        if self._scheduler is None:
            raise RuntimeError("create_instance requires a scheduler")

        existing = self.get_instance(app_id)
        if existing is not None:
            if existing.status in _PROVISIONED_STATUSES:
                return existing
            # A half-finished (initializing) or failed (unavailable) row: reuse it
            # and re-drive node ensure rather than inserting a duplicate.
            return self._ensure_node_and_finalize(
                app_id=app_id,
                node_id=existing.node_id,
                data_path=existing.local_data_path,
                generation=existing.generation,
            )

        node = self._scheduler.pick_node()
        node_id = node.node_id
        data_path = f"{self._apps_root}/{app_id}"

        # 1) durable initializing row (committed before any external I/O)
        generation = self._insert_initializing(app_id, tenant_id, node_id, data_path)
        if generation is None:
            # Lost the insert race to a concurrent provision; reuse the winner.
            winner = self.get_instance(app_id)
            if winner is not None and winner.status in _PROVISIONED_STATUSES:
                return winner
            assert winner is not None
            return self._ensure_node_and_finalize(
                app_id=app_id,
                node_id=winner.node_id,
                data_path=winner.local_data_path,
                generation=winner.generation,
            )

        # 2) Node ensure + self-check OUTSIDE the transaction, then mark ready.
        return self._ensure_node_and_finalize(
            app_id=app_id, node_id=node_id, data_path=data_path, generation=generation
        )

    def _insert_initializing(self, app_id: str, tenant_id: str, node_id: str, data_path: str) -> int | None:
        """Insert the initializing row; return its generation, or None on a UNIQUE race."""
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
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return None
            return instance.generation

    def _ensure_node_and_finalize(
        self, *, app_id: str, node_id: str, data_path: str, generation: int
    ) -> ResolvedInstance:
        """Run node ensure outside any txn, then transition ready (unavailable on failure)."""
        try:
            if self._node_ensure is not None:
                self._node_ensure(app_id, node_id, data_path)
        except Exception:
            self.transition(app_id, AppInstanceStatus.UNAVAILABLE, generation=generation)
            raise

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

    def refresh_config(self, *, app_id: str) -> ResolvedInstance | None:
        """Rebuild the App's container so a newly-saved config snapshot takes effect.

        Config is injected into the container env at create time (see
        ``config_injection`` / the ensure chain), so a running container keeps the
        env it was built with — editing the agent's config does nothing until the
        container is replaced. This tears the stale container down and re-ensures
        it; the injected ``node_ensure`` closure re-reads the *current* active
        snapshot, so the rebuild picks up the new config without this method
        touching config at all.

        Returns ``None`` (no-op) when the app has no provisioned instance yet
        (config saved before any Preview run — the eventual cold-start ensure will
        read the latest snapshot anyway). A node failure during rebuild leaves the
        instance ``unavailable`` (same failure semantics as create/ensure), never
        silently serving on the torn-down container. Node I/O runs OUTSIDE any DB
        transaction.
        """
        instance = self.get_instance(app_id)
        if instance is None:
            return None
        if self._node_recreate is not None:
            self._node_recreate(app_id)
        return self._ensure_node_and_finalize(
            app_id=app_id,
            node_id=instance.node_id,
            data_path=instance.local_data_path,
            generation=instance.generation,
        )


def _to_resolved(instance: AgentAppInstance) -> ResolvedInstance:
    return ResolvedInstance(
        app_id=instance.app_id,
        tenant_id=instance.tenant_id,
        node_id=instance.node_id,
        status=instance.status,
        generation=instance.generation,
        local_data_path=instance.local_data_path,
    )

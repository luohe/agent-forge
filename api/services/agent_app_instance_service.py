"""Control-plane lifecycle for role-scoped Agent App runtime instances.

PostgreSQL owns durable instance identity and lifecycle state. External runtime I/O
is performed only after a short generation claim transaction has committed; every
write-back is fenced by the claimed generation so stale work cannot overwrite a
newer attempt.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol, cast

from sqlalchemy import and_, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from configs import dify_config
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.exceptions import (
    AppInstanceConfigFault,
    AppInstanceInitializing,
    AppInstanceMaintenance,
    AppInstanceUnavailable,
    NodeConfigFault,
    NodeStaleOperation,
)
from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import AgentAppInstance, AgentAppNodeBinding, AppInstanceStatus

logger = logging.getLogger(__name__)

_UNAVAILABLE_STATUSES = frozenset({AppInstanceStatus.UNAVAILABLE, AppInstanceStatus.DELETING})
_PROVISIONED_STATUSES = frozenset({AppInstanceStatus.READY, AppInstanceStatus.RUNNING, AppInstanceStatus.STOPPED})
_CREATE_REDRIVE_STATUSES = frozenset({AppInstanceStatus.UNAVAILABLE})
_ENSURE_CLAIM_STATUSES = frozenset({AppInstanceStatus.READY, AppInstanceStatus.STOPPED, AppInstanceStatus.UNAVAILABLE})
_REFRESH_CLAIM_STATUSES = _PROVISIONED_STATUSES | {AppInstanceStatus.UNAVAILABLE}
_DEFAULT_INITIALIZING_LEASE = timedelta(minutes=5)


@dataclass(frozen=True)
class AppliedConfigIdentity:
    source_kind: str
    source_id: str
    fingerprint: str


@dataclass(frozen=True)
class RuntimeLifecycleOperation:
    """Ownership token passed to an external lifecycle callback."""

    instance_id: str
    key: RuntimeInstanceKey
    tenant_id: str
    node_id: str
    generation: int
    is_current: Callable[[], bool]


@dataclass(frozen=True)
class ResolvedInstance:
    """The trusted role-scoped binding rebuilt from durable state."""

    instance_id: str
    app_id: str
    tenant_id: str
    runtime_role: RuntimeRole
    node_id: str
    status: AppInstanceStatus
    generation: int
    local_data_path: str
    fault_code: str | None
    applied_config_source_kind: str | None
    applied_config_source_id: str | None
    applied_config_fingerprint: str | None

    @property
    def key(self) -> RuntimeInstanceKey:
        return RuntimeInstanceKey(app_id=self.app_id, role=self.runtime_role)


class _RedisStateLike(Protocol):
    def clear_app_runtime_sync(
        self,
        app_id: str | RuntimeInstanceKey,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> None: ...


class _NodeInstanceIndexLike(Protocol):
    """Reverse index ``node_id → live instances`` (ADR-3); writes are best-effort."""

    def add(self, node_id: str, instance_id: str) -> None: ...

    def discard(self, node_id: str, instance_id: str) -> None: ...


class _RuntimeLike(Protocol): ...


class _PickedNodeLike(Protocol):
    @property
    def node_id(self) -> str: ...


class _SchedulerLike(Protocol):
    def pick_node(self) -> _PickedNodeLike: ...


class AgentAppInstanceService:
    """Lifecycle and request resolution for role-scoped App runtimes."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        redis_state: _RedisStateLike,
        runtime: _RuntimeLike,
        app_resolver: Callable[[str, str], str | None] | None = None,
        scheduler: _SchedulerLike | None = None,
        node_ensure: Callable[[RuntimeLifecycleOperation], AppliedConfigIdentity | None] | None = None,
        node_recreate: Callable[[RuntimeLifecycleOperation], None] | None = None,
        node_cleanup: Callable[[RuntimeLifecycleOperation], None] | None = None,
        # No hardcoded default: derive from config so AGENT_NODE_APPS_ROOT stays the single
        # source of truth (worker passes it explicitly; resolve-only callers/tests may omit).
        apps_root: str | None = None,
        clock: Callable[[], datetime] = naive_utc_now,
        initializing_lease: timedelta = _DEFAULT_INITIALIZING_LEASE,
        desired_fingerprint: Callable[[str, str, RuntimeRole], str | None] | None = None,
        node_index: _NodeInstanceIndexLike | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._redis_state = redis_state
        self._runtime = runtime
        self._app_resolver = app_resolver or (lambda _tenant_id, _agent_id: None)
        self._scheduler = scheduler
        self._node_ensure = node_ensure
        self._node_recreate = node_recreate
        self._node_cleanup = node_cleanup
        self._apps_root = (apps_root or dify_config.AGENT_NODE_APPS_ROOT).rstrip("/")
        self._clock = clock
        self._initializing_lease = initializing_lease
        self._desired_fingerprint = desired_fingerprint
        self._node_index = node_index

    def _sync_node_index(self, node_id: str, instance_id: str, status: AppInstanceStatus) -> None:
        """Keep the reverse index mirroring live-container statuses (best-effort).

        Called only AFTER the owning DB commit — a Redis hiccup must never roll
        back lifecycle state; the registration sweep can fall back to a DB scan.
        """
        if self._node_index is None or not node_id:
            return
        try:
            if status in _PROVISIONED_STATUSES:
                self._node_index.add(node_id, instance_id)
            else:
                self._node_index.discard(node_id, instance_id)
        except Exception:
            logger.warning("node instance index sync failed for node %s", node_id, exc_info=True)

    def resolve_for_request(
        self,
        *,
        agent_id: str,
        tenant_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
        require_serviceable: bool = False,
    ) -> ResolvedInstance | None:
        app_id = self._app_resolver(tenant_id, agent_id)
        if app_id is None:
            return None

        resolved = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
        if resolved is not None and require_serviceable:
            self._require_serviceable(resolved)
        return resolved

    def _require_serviceable(self, resolved: ResolvedInstance) -> None:
        if resolved.status == AppInstanceStatus.MAINTENANCE:
            raise AppInstanceMaintenance(f"app {resolved.app_id} is in maintenance mode")
        if resolved.status == AppInstanceStatus.INITIALIZING:
            raise AppInstanceInitializing(f"app {resolved.app_id} instance is still initializing")
        if resolved.status in _UNAVAILABLE_STATUSES:
            if resolved.fault_code:
                raise AppInstanceConfigFault(
                    f"app {resolved.app_id} instance has a terminal fault: {resolved.fault_code}"
                )
            raise AppInstanceUnavailable(f"app {resolved.app_id} instance is not serviceable: {resolved.status}")

    def transition(
        self,
        app_id: str | RuntimeInstanceKey,
        to: AppInstanceStatus,
        *,
        generation: int,
        instance_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
        applied_config: AppliedConfigIdentity | None = None,
        fault_code: str | None = None,
    ) -> bool:
        key = _instance_key(app_id, runtime_role)
        values: dict[str, object] = {"status": to, "updated_at": self._clock()}
        # READY is the terminal good state: reaching it clears any prior fault.
        # UNAVAILABLE carries a terminal fault_code when the node permanently
        # rejected the request; a transient UNAVAILABLE leaves fault_code untouched
        # (it is already None after claim_generation cleared it).
        if to == AppInstanceStatus.READY:
            values["fault_code"] = None
        elif fault_code is not None:
            values["fault_code"] = fault_code
        if applied_config is not None:
            values.update(
                applied_config_source_kind=applied_config.source_kind,
                applied_config_source_id=applied_config.source_id,
                applied_config_fingerprint=applied_config.fingerprint,
            )
        conditions = [
            AgentAppInstance.app_id == key.app_id,
            AgentAppInstance.runtime_role == key.role,
            AgentAppInstance.generation == generation,
            AgentAppInstance.id == instance_id,
        ]
        with self._session_factory() as session:
            # Point-read the immutable node binding first so the reverse index can
            # be re-keyed after commit without trusting caller input.
            node_id = session.scalar(select(AgentAppInstance.node_id).where(AgentAppInstance.id == instance_id))
            result = session.execute(update(AgentAppInstance).where(*conditions).values(**values))
            session.commit()
            if cast(Any, result).rowcount == 1:
                if node_id is not None:
                    self._sync_node_index(node_id, instance_id, to)
                return True
            return False

    def claim_generation(
        self,
        app_id: str | RuntimeInstanceKey,
        *,
        expected_generation: int,
        instance_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
        status: AppInstanceStatus = AppInstanceStatus.INITIALIZING,
        allowed_from: frozenset[AppInstanceStatus] | set[AppInstanceStatus],
        reclaim_stale_initializing: bool = False,
    ) -> int | None:
        """Atomically claim the next generation, optionally reclaiming an expired lease."""
        key = _instance_key(app_id, runtime_role)
        next_generation = expected_generation + 1
        source_condition = AgentAppInstance.status.in_(allowed_from)
        if reclaim_stale_initializing:
            stale_before = self._clock() - self._initializing_lease
            source_condition = or_(
                source_condition,
                and_(
                    AgentAppInstance.status == AppInstanceStatus.INITIALIZING,
                    AgentAppInstance.updated_at < stale_before,
                ),
            )
        conditions = [
            AgentAppInstance.app_id == key.app_id,
            AgentAppInstance.runtime_role == key.role,
            AgentAppInstance.generation == expected_generation,
            AgentAppInstance.id == instance_id,
            source_condition,
        ]
        with self._session_factory() as session:
            node_id = session.scalar(select(AgentAppInstance.node_id).where(AgentAppInstance.id == instance_id))
            result = session.execute(
                update(AgentAppInstance)
                .where(*conditions)
                .values(
                    generation=next_generation,
                    status=status,
                    container_id=None,
                    # An explicit rebuild (config save / publish / manual restart)
                    # re-arms one attempt: any terminal fault is cleared here and
                    # re-lands only if the node rejects the new attempt.
                    fault_code=None,
                    updated_at=self._clock(),
                )
            )
            session.commit()
            if cast(Any, result).rowcount != 1:
                return None
            if node_id is not None:
                self._sync_node_index(node_id, instance_id, status)
            return next_generation

    def get_instance(
        self,
        app_id: str | RuntimeInstanceKey,
        *,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
        tenant_id: str | None = None,
    ) -> ResolvedInstance | None:
        key = _instance_key(app_id, runtime_role)
        with self._session_factory() as session:
            query = session.query(AgentAppInstance).filter_by(app_id=key.app_id, runtime_role=key.role)
            if tenant_id is not None:
                query = query.filter_by(tenant_id=tenant_id)
            instance = query.one_or_none()
            return _to_resolved(instance) if instance is not None else None

    def is_app_in_maintenance(self, app_id: str) -> bool:
        """Whether the app's bound node is explicitly offline for maintenance."""
        from services.agent_runtime_availability import get_app_runtime_availability

        with self._session_factory() as session:
            return get_app_runtime_availability(session, app_id)["reason"] == "node_maintenance"

    def list_instances_for_app(self, *, app_id: str, tenant_id: str) -> list[ResolvedInstance]:
        """Return the durable role bindings that an app deletion must clean."""
        with self._session_factory() as session:
            instances = (
                session.query(AgentAppInstance)
                .filter_by(app_id=app_id, tenant_id=tenant_id)
                .order_by(AgentAppInstance.runtime_role)
                .all()
            )
            return [_to_resolved(instance) for instance in instances]

    def create_instance(
        self,
        *,
        app_id: str,
        tenant_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> ResolvedInstance:
        existing = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
        if existing is not None:
            if existing.status in _PROVISIONED_STATUSES:
                return existing
            return self._claim_ensure_and_finalize(
                existing,
                allowed_from=_CREATE_REDRIVE_STATUSES,
                reclaim_stale_initializing=True,
            )

        node_id = self._resolve_node_id(app_id=app_id, tenant_id=tenant_id)
        data_path = self._allocate_data_path(app_id, runtime_role)
        inserted = self._insert_initializing(app_id, tenant_id, runtime_role, node_id, data_path)
        if not inserted:
            winner = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
            assert winner is not None
            if winner.status in _PROVISIONED_STATUSES:
                return winner
            return self._claim_ensure_and_finalize(
                winner,
                allowed_from=_CREATE_REDRIVE_STATUSES,
                reclaim_stale_initializing=True,
            )

        created = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
        assert created is not None
        return self._ensure_node_and_finalize(
            app_id=created.app_id,
            tenant_id=created.tenant_id,
            runtime_role=created.runtime_role,
            instance_id=created.instance_id,
            node_id=created.node_id,
            generation=created.generation,
        )

    def _allocate_data_path(self, app_id: str, runtime_role: RuntimeRole) -> str:
        return f"{self._apps_root}/{runtime_role.value}/{app_id}"

    def _resolve_node_id(self, *, app_id: str, tenant_id: str) -> str:
        """Placement decision for a new instance row.

        Bound apps (agent-node-placement FR-1) land on their binding's node so
        preview and published share it. Apps without a binding (pre-requirement
        instances) fall back to the legacy scheduler and write the resulting
        binding back, so the next role picks the same node.
        """
        with self._session_factory() as session:
            binding = session.get(AgentAppNodeBinding, app_id)
            if binding is not None:
                return binding.node_id
        if self._scheduler is None:
            raise RuntimeError("create_instance requires a scheduler")
        node_id = self._scheduler.pick_node().node_id
        self._write_back_binding(app_id=app_id, tenant_id=tenant_id, node_id=node_id)
        return node_id

    def _write_back_binding(self, *, app_id: str, tenant_id: str, node_id: str) -> None:
        """Best-effort binding backfill for legacy-fallback instances.

        A conflict means the binding already exists (e.g. the migration
        backfilled it or another role won the race); the existing binding is
        authoritative and kept.
        """
        with self._session_factory() as session:
            session.add(AgentAppNodeBinding(app_id=app_id, tenant_id=tenant_id, node_id=node_id))
            try:
                session.commit()
            except IntegrityError:
                session.rollback()

    def _insert_initializing(
        self,
        app_id: str,
        tenant_id: str,
        runtime_role: RuntimeRole,
        node_id: str,
        data_path: str,
    ) -> bool:
        with self._session_factory() as session:
            session.add(
                AgentAppInstance(
                    app_id=app_id,
                    tenant_id=tenant_id,
                    runtime_role=runtime_role,
                    node_id=node_id,
                    status=AppInstanceStatus.INITIALIZING,
                    generation=0,
                    local_data_path=data_path,
                )
            )
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                return False
            return True

    def _claim_ensure_and_finalize(
        self,
        instance: ResolvedInstance,
        *,
        allowed_from: frozenset[AppInstanceStatus],
        reclaim_stale_initializing: bool = False,
    ) -> ResolvedInstance:
        generation = self.claim_generation(
            instance.app_id,
            runtime_role=instance.runtime_role,
            expected_generation=instance.generation,
            instance_id=instance.instance_id,
            allowed_from=allowed_from,
            reclaim_stale_initializing=reclaim_stale_initializing,
        )
        if generation is None:
            winner = self.get_instance(
                instance.app_id,
                runtime_role=instance.runtime_role,
                tenant_id=instance.tenant_id,
            )
            assert winner is not None
            return winner
        return self._ensure_node_and_finalize(
            app_id=instance.app_id,
            tenant_id=instance.tenant_id,
            runtime_role=instance.runtime_role,
            instance_id=instance.instance_id,
            node_id=instance.node_id,
            generation=generation,
        )

    def _operation(
        self,
        *,
        instance_id: str,
        key: RuntimeInstanceKey,
        tenant_id: str,
        node_id: str,
        generation: int,
    ) -> RuntimeLifecycleOperation:
        return RuntimeLifecycleOperation(
            instance_id=instance_id,
            key=key,
            tenant_id=tenant_id,
            node_id=node_id,
            generation=generation,
            is_current=lambda: self._is_current_operation(instance_id, key, generation),
        )

    def _is_current_operation(self, instance_id: str, key: RuntimeInstanceKey, generation: int) -> bool:
        with self._session_factory() as session:
            return (
                session.query(AgentAppInstance.id)
                .filter_by(
                    id=instance_id,
                    app_id=key.app_id,
                    runtime_role=key.role,
                    generation=generation,
                )
                .scalar()
                is not None
            )

    def _ensure_node_and_finalize(
        self,
        *,
        app_id: str,
        tenant_id: str,
        runtime_role: RuntimeRole,
        instance_id: str,
        node_id: str,
        generation: int,
    ) -> ResolvedInstance:
        operation = self._operation(
            instance_id=instance_id,
            key=RuntimeInstanceKey(app_id=app_id, role=runtime_role),
            tenant_id=tenant_id,
            node_id=node_id,
            generation=generation,
        )
        applied_config: AppliedConfigIdentity | None = None
        try:
            if self._node_ensure is not None and operation.is_current():
                applied_config = self._node_ensure(operation)
        except NodeConfigFault as fault:
            # Permanent node-side rejection: retrying cannot succeed until the
            # deployment is fixed. Record the terminal fault and return the now
            # UNAVAILABLE row WITHOUT raising, so the task ends cleanly instead of
            # re-queuing forever.
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance_id,
                generation=generation,
                fault_code=fault.code,
            )
            resolved = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
            assert resolved is not None
            return resolved
        except NodeStaleOperation:
            # Superseded or unknown server-side (another generation won, or the
            # instance is gone there): the operation is effectively complete, so
            # leave state alone and return the current row.
            resolved = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
            assert resolved is not None
            return resolved
        except Exception:
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance_id,
                generation=generation,
            )
            raise

        finalized = self.transition(
            app_id,
            AppInstanceStatus.READY,
            runtime_role=runtime_role,
            instance_id=instance_id,
            generation=generation,
            applied_config=applied_config,
        )
        resolved = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
        if not finalized:
            assert resolved is not None
            return resolved
        assert resolved is not None
        return resolved

    def delete_instance(
        self,
        *,
        app_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> bool:
        """Await role-scoped cleanup and delete only the exact durable binding."""
        instance = self.get_instance(app_id, runtime_role=runtime_role)
        if instance is None:
            return False
        return self.cleanup_instance(instance)

    def cleanup_instance(self, instance: ResolvedInstance) -> bool:
        """Clean one exact instance generation; classified faults still delete the row.

        Fault classification (decision 4): a ``NodeStaleOperation`` means the node
        already holds nothing for this instance (superseded or unknown), so the
        binding is dropped silently. A ``NodeConfigFault`` means teardown was
        rejected before running, so the container and local directory may remain on
        the node; the row is still deleted (a correct console never sends a
        malformed destroy) but with an explicit warning. Transient failures
        propagate so the caller's bounded retry re-attempts cleanup.
        """
        operation = self._operation(
            instance_id=instance.instance_id,
            key=instance.key,
            tenant_id=instance.tenant_id,
            node_id=instance.node_id,
            generation=instance.generation,
        )
        if not operation.is_current():
            return False
        if self._node_cleanup is not None:
            try:
                self._node_cleanup(operation)
            except NodeStaleOperation:
                logger.info(
                    "agent app runtime already absent on node for app %s role %s; dropping binding",
                    instance.app_id,
                    instance.runtime_role.value,
                )
            except NodeConfigFault as fault:
                logger.warning(
                    "agent app runtime teardown rejected (%s) for app %s role %s; "
                    "the container and local directory may remain on the node",
                    fault.code,
                    instance.app_id,
                    instance.runtime_role.value,
                )
        if not operation.is_current():
            return False

        with self._session_factory() as session:
            result = (
                session.query(AgentAppInstance)
                .filter_by(
                    id=instance.instance_id,
                    app_id=instance.app_id,
                    tenant_id=instance.tenant_id,
                    runtime_role=instance.runtime_role,
                    generation=instance.generation,
                )
                .delete()
            )
            session.commit()
        if result != 1:
            return False
        if instance.node_id:
            self._sync_node_index(instance.node_id, instance.instance_id, AppInstanceStatus.DELETING)
        try:
            self._redis_state.clear_app_runtime_sync(instance.key)
        except Exception:
            logger.warning(
                "Failed to clear app runtime state for app %s role %s after durable cleanup",
                instance.app_id,
                instance.runtime_role.value,
                exc_info=True,
            )
        return True

    def ensure_running(
        self,
        *,
        app_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> ResolvedInstance | None:
        instance = self.get_instance(app_id, runtime_role=runtime_role)
        if instance is None:
            return None
        generation = self.claim_generation(
            app_id,
            runtime_role=runtime_role,
            instance_id=instance.instance_id,
            expected_generation=instance.generation,
            allowed_from=_ENSURE_CLAIM_STATUSES,
        )
        if generation is None:
            return self.get_instance(app_id, runtime_role=runtime_role)
        operation = self._operation(
            instance_id=instance.instance_id,
            key=instance.key,
            tenant_id=instance.tenant_id,
            node_id=instance.node_id,
            generation=generation,
        )
        applied_config: AppliedConfigIdentity | None = None
        try:
            if self._node_ensure is not None and operation.is_current():
                applied_config = self._node_ensure(operation)
        except NodeConfigFault as fault:
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance.instance_id,
                generation=generation,
                fault_code=fault.code,
            )
            return self.get_instance(app_id, runtime_role=runtime_role)
        except NodeStaleOperation:
            return self.get_instance(app_id, runtime_role=runtime_role)
        except Exception:
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance.instance_id,
                generation=generation,
            )
            raise
        finalized = self.transition(
            app_id,
            AppInstanceStatus.RUNNING,
            runtime_role=runtime_role,
            instance_id=instance.instance_id,
            generation=generation,
            applied_config=applied_config,
        )
        resolved = self.get_instance(app_id, runtime_role=runtime_role)
        if not finalized:
            return resolved
        return resolved

    def refresh_config(
        self,
        *,
        app_id: str,
        tenant_id: str,
        runtime_role: RuntimeRole = RuntimeRole.PREVIEW,
    ) -> ResolvedInstance | None:
        # recreate rebuilds an *existing* container in place; it presupposes a live
        # container. Two states break that presupposition and must fall back to a
        # full provision (create_instance → ensure), not recreate:
        #   - no instance row yet (first publish of a role never provisioned)
        #   - a non-serviceable row (unavailable/deleting) whose container is already
        #     gone (e.g. a node restart swept it) — recreate would 409 on the absent
        #     container and loop.
        # create_instance already handles both (fresh insert, or claim+ensure of a
        # non-provisioned row), so delegate. tenant_id is required and comes from the
        # caller's trusted apps-row lookup (api-tenant-boundary).
        #
        # A live instance whose applied fingerprint already matches the active
        # snapshot must not be recreated. Queued duplicates (a drift check and the
        # 409s it causes) otherwise each claim a new generation after the previous
        # task has set the row back to ready.
        instance = self.get_instance(app_id, runtime_role=runtime_role, tenant_id=tenant_id)
        if (
            instance is not None
            and instance.status in _PROVISIONED_STATUSES
            and self._applied_fingerprint_matches(instance, tenant_id)
        ):
            return instance
        if instance is None or instance.status not in _PROVISIONED_STATUSES:
            return self.create_instance(app_id=app_id, tenant_id=tenant_id, runtime_role=runtime_role)
        generation = self.claim_generation(
            app_id,
            runtime_role=runtime_role,
            instance_id=instance.instance_id,
            expected_generation=instance.generation,
            allowed_from=_REFRESH_CLAIM_STATUSES,
        )
        if generation is None:
            return self.get_instance(app_id, runtime_role=runtime_role)
        operation = self._operation(
            instance_id=instance.instance_id,
            key=instance.key,
            tenant_id=instance.tenant_id,
            node_id=instance.node_id,
            generation=generation,
        )
        try:
            if self._node_recreate is not None and operation.is_current():
                self._node_recreate(operation)
        except NodeConfigFault as fault:
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance.instance_id,
                generation=generation,
                fault_code=fault.code,
            )
            return self.get_instance(app_id, runtime_role=runtime_role)
        except NodeStaleOperation:
            # Recreate's destroy found nothing on the node (container swept
            # out-of-band, or already superseded) — the node's recreate endpoint
            # only ever emits ``stale_runtime_instance`` for destroy, never an
            # identity conflict, so this means "nothing to tear down", not "another
            # generation won". There is nothing to destroy, so fall through to
            # ensure rather than leaving the row INITIALIZING with no container.
            pass
        except Exception:
            self.transition(
                app_id,
                AppInstanceStatus.UNAVAILABLE,
                runtime_role=runtime_role,
                instance_id=instance.instance_id,
                generation=generation,
            )
            raise
        return self._ensure_node_and_finalize(
            app_id=app_id,
            tenant_id=instance.tenant_id,
            runtime_role=runtime_role,
            instance_id=instance.instance_id,
            node_id=instance.node_id,
            generation=generation,
        )

    def _applied_fingerprint_matches(self, instance: ResolvedInstance, tenant_id: str) -> bool:
        """True when this live instance was already built from the desired snapshot.

        A missing applied fingerprint is unknown, not a match, so a bare ensure can
        still be rebuilt once a snapshot exists. Comparison failures fall through
        to the rebuild rather than leaving a stale container in place.
        """
        applied = instance.applied_config_fingerprint
        if not applied or self._desired_fingerprint is None:
            return False
        try:
            desired = self._desired_fingerprint(instance.app_id, tenant_id, instance.runtime_role)
        except Exception:
            logger.exception("desired config fingerprint lookup failed for app %s", instance.app_id)
            return False
        return desired is not None and desired == applied


def _instance_key(app_id: str | RuntimeInstanceKey, runtime_role: RuntimeRole) -> RuntimeInstanceKey:
    if isinstance(app_id, RuntimeInstanceKey):
        return app_id
    return RuntimeInstanceKey(app_id=app_id, role=runtime_role)


def _to_resolved(instance: AgentAppInstance) -> ResolvedInstance:
    return ResolvedInstance(
        instance_id=instance.id,
        app_id=instance.app_id,
        tenant_id=instance.tenant_id,
        runtime_role=instance.runtime_role,
        node_id=instance.node_id,
        status=instance.status,
        generation=instance.generation,
        local_data_path=instance.local_data_path,
        fault_code=instance.fault_code,
        applied_config_source_kind=instance.applied_config_source_kind,
        applied_config_source_id=instance.applied_config_source_id,
        applied_config_fingerprint=instance.applied_config_fingerprint,
    )

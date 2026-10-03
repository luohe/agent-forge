"""Shared entry point for system-triggered (non-interactive) Agent Sessions.

``SystemTriggeredSessionService`` turns a system event (schedule expiry, inbound
webhook) into one controlled, auditable, tenant-scoped Agent Session run, without
a frontend user, an SSE subscriber, or a HITL wait. It is the shared runtime
entry both schedule and webhook trigger sources converge on.

This module owns the value objects (``TriggerContext`` / ``TriggerRunResult``),
the trusted system principal factory, and tenant-owner resolution. The blocking
consumer, audit write, and ``run()`` orchestration land in the same service as
follow-on phases.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRequest, RuntimeRole
from libs.datetime_utils import naive_utc_now
from models.account import Account, AccountStatus, TenantAccountJoin, TenantAccountRole
from models.enums import AppTriggerType, CreatorUserRole, WorkflowTriggerStatus
from models.trigger import WorkflowTriggerLog
from services.agent_service_api_service import AgentServiceRunError


@dataclass(frozen=True)
class TriggerContext:
    """Bridge-facing input for one system-triggered session run.

    ``text`` (business content layer → ``RuntimeInput.text``) and ``metadata``
    (trigger metadata layer → ``WorkflowTriggerLog.trigger_data``) are both
    constructed by the trigger source; bridge only maps them. ``session_id=None``
    means first create; a non-None value reuses that session for a follow-up run.
    """

    trigger_type: Literal["schedule", "webhook"]
    text: str
    metadata: dict[str, Any]
    session_id: str | None = None
    timeout: float = 0.0


@dataclass(frozen=True)
class TriggerRunResult:
    """Bridge-facing outcome of one system-triggered session run."""

    session_id: str
    run_id: str
    status: str
    answer: str
    error: str | None = None
    elapsed_time: float = 0.0


def _system_runtime_request(app_model: Any, account: Account) -> RuntimeRequest:
    """Build the trusted system principal for a publisher-identity session.

    Only an ``ACTIVE`` account may be injected; anything else raises
    ``principal_unavailable`` (no fallback, PRD §10.4).
    """
    if account.status != AccountStatus.ACTIVE:
        raise AgentServiceRunError(
            "principal_unavailable",
            "The tenant owner account is not active.",
            status=422,
        )

    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=str(app_model.tenant_id),
            actor_type="account",
            actor_id=str(account.id),
            authenticated_app_id=str(app_model.id),
        ),
        role=RuntimeRole.PUBLISHED,
    )


def _resolve_tenant_owner(session: Session, tenant_id: str) -> Account:
    """Resolve the tenant owner account for a system-triggered principal.

    The owner is the authoritative source: it comes from the tenant-account join
    with ``role == OWNER`` (never ``App.created_by``, which is nullable and means
    the app creator). A missing join or a missing/disabled account raises
    ``principal_unavailable`` (no fallback).
    """
    join = session.scalar(
        select(TenantAccountJoin).where(
            TenantAccountJoin.tenant_id == tenant_id,
            TenantAccountJoin.role == TenantAccountRole.OWNER,
        )
    )
    account = session.get(Account, join.account_id) if join is not None else None

    if account is None or account.status != AccountStatus.ACTIVE:
        raise AgentServiceRunError(
            "principal_unavailable",
            "The tenant has no active owner account.",
            status=422,
        )

    return account


@dataclass(frozen=True)
class CeleryMeta:
    """Celery delivery identity for one system-triggered session run.

    ``queue_name`` is required (the audit row is non-null); ``task_id`` and
    ``retry_count`` are only meaningful inside an actual Celery worker. The
    bridge itself runs synchronously and records whatever the caller observed.
    """

    task_id: str | None
    queue_name: str
    retry_count: int


_TRIGGER_TYPE = {
    "schedule": AppTriggerType.SCHEDULE,
    "webhook": AppTriggerType.WEBHOOK,
}


def _write_trigger_log(
    session: Session,
    *,
    app_model: Any,
    account: Account,
    trigger_context: TriggerContext,
    status: WorkflowTriggerStatus,
    run_result: TriggerRunResult | None = None,
    celery_meta: CeleryMeta | None = None,
) -> WorkflowTriggerLog:
    """Persist the audit row for one system-triggered session run.

    An agent has no workflow, so ``workflow_id`` is stamped with the app id for
    lookup integrity (the ``workflow_trigger_log_workflow_id_idx`` is the only
    foreign-key-ish index we have). Serialized columns are JSON-encoded text;
    a failed run keeps its raw terminal payload in ``error``.
    """
    log = WorkflowTriggerLog(
        tenant_id=str(app_model.tenant_id),
        app_id=str(app_model.id),
        workflow_id=str(app_model.id),
        workflow_run_id=None,
        session_id=run_result.session_id if run_result else trigger_context.session_id,
        run_id=run_result.run_id if run_result else None,
        root_node_id=None,
        trigger_metadata=json.dumps(trigger_context.metadata, ensure_ascii=False),
        trigger_type=_TRIGGER_TYPE[trigger_context.trigger_type],
        trigger_data=json.dumps(trigger_context.metadata, ensure_ascii=False),
        inputs="{}",
        outputs=json.dumps({"answer": run_result.answer}) if run_result else None,
        status=status,
        error=run_result.error if run_result else None,
        queue_name=celery_meta.queue_name if celery_meta else "",
        celery_task_id=celery_meta.task_id if celery_meta else None,
        retry_count=celery_meta.retry_count if celery_meta else 0,
        created_by_role=CreatorUserRole.ACCOUNT,
        created_by=str(account.id),
        triggered_at=naive_utc_now(),
        finished_at=naive_utc_now() if run_result else None,
        elapsed_time=run_result.elapsed_time if run_result else None,
    )
    session.add(log)
    return log


class SystemTriggeredSessionService:
    """Placeholder facade; the blocking consumer and ``run()`` orchestration are
    wired in follow-on phases (阶段 D/E)."""

    pass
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

import hashlib
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.agent_sdk.application.session_runtime.contracts import (
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade, RuntimeRunExecution
from libs.datetime_utils import naive_utc_now
from models.account import Account, AccountStatus, TenantAccountJoin, TenantAccountRole
from models.enums import AppTriggerType, CreatorUserRole, WorkflowTriggerStatus
from models.trigger import WorkflowTriggerLog
from services.agent_service_api_service import (
    AgentServiceRunError,
    AgentServiceRunTimeoutError,
    iter_until,
)
from services.agent_session_continuity import find_session_by_conversation_key
from services.trigger.trigger_login_binding_crypto_service import (
    cleanup_run_scoped_keys,
    prepare_for_run,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TriggerContext:
    """Bridge-facing input for one system-triggered session run.

    ``text`` (business content layer → ``RuntimeInput.text``) and ``metadata``
    (trigger metadata layer → ``WorkflowTriggerLog.trigger_data``) are both
    constructed by the trigger source; bridge only maps them. ``session_id=None``
    means first create; a non-None value reuses that session for a follow-up run.

    ``conversation_key`` (trigger-session-continuity P1): namespaced key
    (e.g. ``webhook:<tid>:42`` / ``trigger:<tid>`` / ``<provider>::<tid>::<key>``)
    resolved by ConversationKeyResolver at the trigger source. When set, the
    bridge attempts to find the latest succeeded session for this key within
    ``continuity_window_seconds`` and resume it; failures are categorised and
    fall back to a fresh session.
    """

    trigger_type: Literal["schedule", "webhook", "plugin"]
    text: str
    metadata: dict[str, Any]
    session_id: str | None = None
    conversation_key: str | None = None
    continuity_window_seconds: int = 1800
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
    resume_attempted: bool = False
    resume_outcome: str | None = None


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
    "plugin": AppTriggerType.PLUGIN,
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
        conversation_key=trigger_context.conversation_key,
        resume_attempted=run_result.resume_attempted if run_result else False,
        resume_outcome=run_result.resume_outcome if run_result else None,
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
    """System-event → one tenant-scoped, non-interactive Agent Session run.

    Orchestrates the five bridge responsibilities around a single blocking run:
    trusted system principal, ``dontAsk`` injection (via ``response_mode="blocking"``
    → ``RunExecutionPolicy.blocking()``), TriggerData mapping, blocking consumption,
    and the audit write. No frontend user, SSE subscriber, or HITL wait.
    """

    def __init__(
        self,
        *,
        facade: AgentSessionRuntimeFacade,
        session_factory: Any,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._facade = facade
        self._session_factory = session_factory
        self._clock = clock

    def run(
        self,
        app_model: Any,
        account: Account,
        trigger_context: TriggerContext,
        *,
        celery_meta: CeleryMeta | None = None,
        log_failure: bool = True,
    ) -> TriggerRunResult:
        start = self._clock()
        runtime_request = _system_runtime_request(app_model, account)

        # trigger-session-continuity P1: 串行化同 trigger 并发(决策 6)。
        # advisory lock 与 Log 写入同事务,保证后续并发能看到之前的 Log,
        # 反查不会出现幻影。trigger_id 来自 metadata(由 trigger 任务层设置)。
        trigger_id = str(trigger_context.metadata.get("trigger_id", ""))
        with self._session_factory.create_session() as lock_session:
            if trigger_id:
                self._acquire_trigger_advisory_lock(lock_session, trigger_id)

            resume_attempted = False
            resume_outcome: str | None = None
            session_id: str | None = trigger_context.session_id

            # 决策 5/7: 反查由内嵌的 services.agent_session_continuity 完成,
            # 反查失败/超窗/找不到都归因到 resume_outcome,不静默吞。
            if trigger_context.conversation_key:
                resume_attempted = True
                last_sid: str | None = None
                try:
                    last_sid = find_session_by_conversation_key(
                        lock_session,
                        scope="trigger",
                        conversation_key=trigger_context.conversation_key,
                        tenant_id=str(app_model.tenant_id),
                        app_id=str(app_model.id),
                        within_seconds=trigger_context.continuity_window_seconds,
                    )
                except Exception:
                    logger.exception(
                        "find_session_by_conversation_key failed tenant=%s app=%s key=%s",
                        app_model.tenant_id,
                        app_model.id,
                        trigger_context.conversation_key,
                    )
                    resume_outcome = "failed_runtime_error"

                if last_sid:
                    session_id = last_sid
                    resume_outcome = "success"  # 暂记;若后续 execute_run 失败则改为具体归因
                elif resume_outcome is None:
                    resume_outcome = "failed_conversation_not_found"
            else:
                resume_outcome = "failed_no_hint"

            if session_id is None:
                session_id = self._facade.create_session(runtime_request).session_id

            login_binding_audit: dict[str, Any] | None = None
            cleaned_session_ids: set[str] = set()
            try:
                login_binding_audit = self._prepare_login_binding(
                    tenant_id=str(app_model.tenant_id),
                    trigger_id=trigger_id,
                    session_id=session_id,
                    trigger_context=trigger_context,
                )
                if login_binding_audit is not None:
                    trigger_context.metadata["login_binding_inject"] = login_binding_audit

                deadline = start + trigger_context.timeout
                result: TriggerRunResult | None = None
                try:
                    result = self._execute_and_consume(runtime_request, session_id, trigger_context, deadline, start)
                except AgentServiceRunTimeoutError as exc:
                    # _execute_and_consume 内已 stop(execution.run_id);此处不再重复 stop。
                    result = self._failed_result(session_id, "", exc, self._clock() - start)
                except AgentServiceRunError as exc:
                    # resume 失败时归因到 resume_outcome,并降级到新建 session
                    if resume_attempted and self._is_resume_failure(exc) and trigger_context.conversation_key:
                        resume_outcome = self._categorize_resume_failure(exc)
                        logger.info(
                            "resume failed (%s), falling back to new session: tenant=%s trigger_id=%s key=%s",
                            resume_outcome,
                            app_model.tenant_id,
                            trigger_id,
                            trigger_context.conversation_key,
                        )
                        # 清理 resume 失败的旧 session 的 run-scoped keys,避免泄漏
                        self._cleanup_login_binding(
                            tenant_id=str(app_model.tenant_id),
                            trigger_id=trigger_id,
                            session_id=session_id,
                        )
                        cleaned_session_ids.add(session_id)

                        session_id = self._facade.create_session(runtime_request).session_id
                        # 新 session_id 需要重新写 run-scoped keys
                        login_binding_audit = self._prepare_login_binding(
                            tenant_id=str(app_model.tenant_id),
                            trigger_id=trigger_id,
                            session_id=session_id,
                            trigger_context=trigger_context,
                        )
                        if login_binding_audit is not None:
                            trigger_context.metadata["login_binding_inject"] = login_binding_audit

                        try:
                            result = self._execute_and_consume(
                                runtime_request, session_id, trigger_context, deadline, start
                            )
                        except AgentServiceRunError as inner:
                            result = self._failed_result(session_id, "", inner, self._clock() - start)
                    else:
                        result = self._failed_result(session_id, "", exc, self._clock() - start)

                assert result is not None
                result = TriggerRunResult(
                    session_id=result.session_id,
                    run_id=result.run_id,
                    status=result.status,
                    answer=result.answer,
                    error=result.error,
                    elapsed_time=result.elapsed_time,
                    resume_attempted=resume_attempted,
                    resume_outcome=result.resume_outcome or resume_outcome,
                )

                if log_failure or result.status == "succeeded":
                    self._write_audit_and_commit_in_session(
                        lock_session,
                        app_model,
                        account,
                        trigger_context,
                        (
                            WorkflowTriggerStatus.SUCCEEDED
                            if result.status == "succeeded"
                            else WorkflowTriggerStatus.FAILED
                        ),
                        result,
                        celery_meta,
                    )
                return result
            finally:
                if session_id and session_id not in cleaned_session_ids:
                    self._cleanup_login_binding(
                        tenant_id=str(app_model.tenant_id),
                        trigger_id=trigger_id,
                        session_id=session_id,
                    )

    def _execute_and_consume(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        trigger_context: TriggerContext,
        deadline: float,
        start: float,
    ) -> TriggerRunResult:
        """执行一次 run 并消费到 terminal。跟随原 run() 的核心路径。"""
        execution = self._facade.execute_run(
            runtime_request,
            session_id,
            RuntimeInput(
                client_message_id=str(uuid4()),
                text=trigger_context.text,
                response_mode="blocking",
                ephemeral=True,
            ),
        )
        try:
            answer, status = self._consume(execution, deadline)
            return TriggerRunResult(
                session_id=session_id,
                run_id=execution.run_id,
                status=status,
                answer=answer,
                error=None,
                elapsed_time=self._clock() - start,
            )
        except AgentServiceRunTimeoutError:
            self._stop_timed_out_run(runtime_request, session_id, execution.run_id)
            raise
        finally:
            execution.close()

    @staticmethod
    def _acquire_trigger_advisory_lock(session: Session, trigger_id: str) -> None:
        """PG advisory xact lock,与事务同生命周期。同 trigger_id 并发串行化。"""
        lock_id = int.from_bytes(
            hashlib.sha256(f"trigger:{trigger_id}".encode()).digest()[:8],
            "big",
            signed=True,
        )
        session.execute(text("SELECT pg_advisory_xact_lock(:lid)"), {"lid": lock_id})

    @staticmethod
    def _prepare_login_binding(
        *,
        tenant_id: str,
        trigger_id: str,
        session_id: str,
        trigger_context: TriggerContext,
    ) -> dict[str, Any] | None:
        """task 层 login_binding 注入移交 bridge(决策:bridge 内调 prepare)。

        返回的 dict 注入 ``trigger_context.metadata["login_binding_inject"]``;
        任何 prepare 异常仅记日志,不阻塞 trigger run(契约:业务保底)。
        无 binding 或全 skipped 时返回 None。
        """
        if not trigger_id:
            return None
        try:
            prep = prepare_for_run(
                tenant_id=tenant_id,
                trigger_id=trigger_id,
                session_id=session_id,
            )
        except Exception:
            logger.exception(
                "prepare_for_run failed tenant=%s trigger=%s session=%s",
                tenant_id,
                trigger_id,
                session_id,
            )
            return None
        if prep.skipped:
            logger.warning(
                "trigger %s 跳过 %d 个 binding 失效: %s",
                trigger_id,
                len(prep.skipped),
                [s.binding_id for s in prep.skipped],
            )
        if not (prep.ok or prep.skipped):
            return None
        return {
            "active_count": prep.active_count,
            "skipped": [
                {"binding_id": s.binding_id, "registered_domain": s.registered_domain, "reason": s.reason}
                for s in prep.skipped
            ],
        }

    @staticmethod
    def _cleanup_login_binding(
        *,
        tenant_id: str,
        trigger_id: str,
        session_id: str,
    ) -> None:
        """清理 run-scoped Redis 键;失败仅记日志。"""
        if not trigger_id:
            return
        try:
            cleanup_run_scoped_keys(
                tenant_id=tenant_id,
                trigger_id=trigger_id,
                session_id=session_id,
            )
        except Exception:
            logger.exception(
                "cleanup_run_scoped_keys failed tenant=%s trigger=%s session=%s",
                tenant_id,
                trigger_id,
                session_id,
            )

    @staticmethod
    def _is_resume_failure(exc: AgentServiceRunError) -> bool:
        """判定异常是否属于 resume 失败(vs 业务执行失败)。"""
        return exc.code in {
            "session_not_found",
            "session_missing",
            "transcript_missing",
            "transcript_not_found",
            "session_reclaimed",
            "session_id_in_use",
        }

    @staticmethod
    def _categorize_resume_failure(exc: AgentServiceRunError) -> str:
        """把异常归因到 resume_outcome 枚举。"""
        code = exc.code
        if code in {"session_not_found", "session_missing", "session_reclaimed"}:
            return "failed_session_not_found"
        if code in {"transcript_missing", "transcript_not_found"}:
            return "failed_transcript_missing"
        return "failed_runtime_error"

    def _consume(self, execution: RuntimeRunExecution, deadline: float) -> tuple[str, str]:
        answer: list[str] = []
        for item in iter_until(execution, deadline, self._clock):
            event = item.event
            if event is None:
                continue
            if event.type == "text":
                answer.append(str(event.payload.get("answer", "")))
            elif event.type == "terminal":
                code = str(event.payload.get("code", "runtime_error"))
                if code != "completed":
                    raise AgentServiceRunError(
                        code,
                        "Agent run failed.",
                        int(event.payload.get("status", 500)),
                        details=event.payload,
                    )
                return "".join(answer), "succeeded"
        raise AgentServiceRunError("runtime_unavailable", "Agent run ended without a terminal event.", 409)

    def _stop_timed_out_run(self, runtime_request: RuntimeRequest, session_id: str, run_id: str) -> None:
        try:
            self._facade.stop(
                runtime_request,
                StopTarget(session_id=session_id, run_id=run_id),
                client_message_id=str(uuid4()),
            )
        except Exception:
            logger.exception("Failed to stop timed-out Agent run session_id=%s run_id=%s", session_id, run_id)

    def _failed_result(
        self, session_id: str, run_id: str, exc: AgentServiceRunError, elapsed: float
    ) -> TriggerRunResult:
        return TriggerRunResult(
            session_id=session_id,
            run_id=run_id,
            status="failed",
            answer="",
            error=json.dumps(exc.details, ensure_ascii=False) if exc.details else str(exc),
            elapsed_time=elapsed,
        )

    def _write_audit_and_commit(
        self,
        app_model: Any,
        account: Account,
        trigger_context: TriggerContext,
        status: WorkflowTriggerStatus,
        run_result: TriggerRunResult,
        celery_meta: CeleryMeta | None,
    ) -> None:
        with self._session_factory.create_session() as session:
            self._write_audit_and_commit_in_session(
                session, app_model, account, trigger_context, status, run_result, celery_meta
            )

    def _write_audit_and_commit_in_session(
        self,
        session: Session,
        app_model: Any,
        account: Account,
        trigger_context: TriggerContext,
        status: WorkflowTriggerStatus,
        run_result: TriggerRunResult,
        celery_meta: CeleryMeta | None,
    ) -> None:
        """与 advisory_lock 同事务的 Log 写入。

        决策 6:Log 写入必须在 advisory lock 释放之前,否则下一个并发的反查询不到本次。
        """
        _write_trigger_log(
            session,
            app_model=app_model,
            account=account,
            trigger_context=trigger_context,
            status=status,
            run_result=run_result,
            celery_meta=celery_meta,
        )
        session.commit()

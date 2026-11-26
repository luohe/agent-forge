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
from models.offline_login_binding import OfflineLoginBindingScope
from models.trigger import WorkflowTriggerLog
from services.agent_service_api_service import (
    AgentServiceRunError,
    AgentServiceRunTimeoutError,
    iter_until,
)
from services.agent_session_continuity import find_session_by_conversation_key
from services.offline_login_binding.crypto_service import prepare_for_run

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

    ``text`` is the first message of a session and includes the trigger prompt.
    ``resume_text``, when set, replaces it on a resumed session so that prompt
    is not copied into the transcript on every subsequent fire. A resume that
    falls back to a new session uses ``text`` again.
    """

    trigger_type: Literal["schedule", "webhook", "plugin"]
    text: str
    metadata: dict[str, Any]
    session_id: str | None = None
    conversation_key: str | None = None
    continuity_window_seconds: int = 1800
    timeout: float = 0.0
    resume_text: str | None = None


# Short user turn used when a resumed session has no new event payload
# (schedule ticks, or a plugin prompt with no event body). The original
# instruction is already in the transcript.
TRIGGER_RESUME_CONTINUATION = "触发器再次触发。请沿用本会话中已经给出的指令继续执行，不要复述指令。"


def trigger_messages(*, instruction: str, payload: str) -> tuple[str, str | None]:
    """Split a trigger fire into the first-session message and the resume message.

    The instruction prompt is prepended only for a new session. A resumed
    session receives ``payload`` alone. When the fire has no separate payload,
    the resume message is a short continuation cue. No instruction means every
    fire sends ``payload`` (``resume_text`` stays unset).
    """
    instruction = instruction.strip()
    payload = payload.strip()
    if instruction and payload:
        return f"{instruction}\n\n{payload}", payload
    if instruction:
        return instruction, TRIGGER_RESUME_CONTINUATION
    return payload, None


def _run_text(trigger_context: TriggerContext, *, resumed: bool) -> str:
    if resumed and trigger_context.resume_text:
        return trigger_context.resume_text
    return trigger_context.text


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
    "plugin": AppTriggerType.PLUGIN,
}

# MySQL GET_LOCK timeout (seconds). The anchor lock is narrow (released on anchor
# commit, millisecond-scale); this is only a safety valve against a stuck/leaked
# holder so a trigger run is never blocked indefinitely.
_TRIGGER_LOCK_TIMEOUT_SECONDS = 30


def _write_trigger_log(
    session: Session,
    *,
    app_model: Any,
    account: Account,
    trigger_context: TriggerContext,
    status: WorkflowTriggerStatus,
    session_id: str | None = None,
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
        # 新 Agent 无 workflow run，列保留但恒为 None
        workflow_run_id=None,
        # session_id 取值序:终态 run_result > 锁内锚点解析结果 > trigger 源传入
        session_id=run_result.session_id if run_result else (session_id or trigger_context.session_id),
        run_id=run_result.run_id if run_result else None,
        conversation_key=trigger_context.conversation_key,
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

        # trigger-session-continuity P1 窄锁模型(决策 6 修订):
        #   advisory lock 只承担"conversation_key → session_id 首次分配 + RUNNING 锚点
        #   落库"的原子性(毫秒级);run 本身的串行交给 runner SessionActor(start_run
        #   排队)。锚点提交后立即放锁,并发后继在同一 session 上排队推进,同 trigger
        #   并发不再被锁串行等待。
        trigger_id = str(trigger_context.metadata.get("trigger_id", ""))
        session_id: str | None = trigger_context.session_id
        did_resume = False
        anchor_log_id: str | None = None

        # 决策 5/7: 反查由 services.agent_session_continuity 完成;失败/超窗/找不到
        # 静默降级新建(反查含 running|succeeded 锚点,见 agent_session_continuity)。
        # webhook celery 重试的中间 attempt(log_failure=False)原本"不留审计痕迹";
        # 但 conversation_key 存在时锚点必须先行(并发分配原子性),该行无论如何都留下。
        write_anchor = bool(trigger_context.conversation_key) or log_failure
        with self._session_factory.create_session() as anchor_session:
            release_lock: Callable[[], None] | None = None
            if trigger_id:
                release_lock = self._acquire_trigger_advisory_lock(anchor_session, trigger_id)

            try:
                if trigger_context.conversation_key:
                    last_sid: str | None = None
                    try:
                        last_sid = find_session_by_conversation_key(
                            anchor_session,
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

                    if last_sid:
                        session_id = last_sid
                        did_resume = True

                if session_id is None:
                    session_id = self._facade.create_session(runtime_request).session_id

                if write_anchor:
                    anchor_log_id = _write_trigger_log(
                        anchor_session,
                        app_model=app_model,
                        account=account,
                        trigger_context=trigger_context,
                        status=WorkflowTriggerStatus.RUNNING,
                        session_id=session_id,
                        celery_meta=celery_meta,
                    ).id
                anchor_session.commit()
            finally:
                # MySQL GET_LOCK is connection-scoped, not transaction-scoped: the
                # anchor commit does NOT release it, so release here on both the
                # commit and exception paths (PG returns None, nothing to release).
                if release_lock is not None:
                    release_lock()

        # ── Phase 2(锁外):login-binding 注入 + execute + 终态回填 ──
        login_binding_audit = self._prepare_login_binding(
            tenant_id=str(app_model.tenant_id),
            trigger_id=trigger_id,
            session_id=session_id,
            trigger_context=trigger_context,
        )
        self._inject_login_binding(trigger_context, login_binding_audit)
        try:
            result = self._execute_with_resume_fallback(
                runtime_request,
                app_model=app_model,
                trigger_id=trigger_id,
                did_resume=did_resume,
                session_id=session_id,
                trigger_context=trigger_context,
                start=start,
            )
        except Exception as exc:
            # 非 AgentServiceRunError 族(未映射的 HTTPStatusError、SessionBusy、
            # RuntimeControlRejected、InstanceUnavailable 等)统一归一 failed:
            # task 层按 result.status 决策 retry,末次 attempt 落 FAILED 行;
            # 裸异常不可逃出 bridge(旧行为:celery task 直接死、不重试、无审计)。
            logger.exception("trigger run failed with non-run error: session=%s trigger=%s", session_id, trigger_id)
            result = self._failed_generic_result(session_id, exc, self._clock() - start)

        # login-binding 的 run-scoped Redis 键改为 TTL 自然过期(≤15min),bridge 不再
        # 主动删键:并发同 session 的多个 run 共享同一 binding,先收尾的 run 删键会让
        # 仍在排队的 run 拿不到注入(TTL 化决策)。

        if anchor_log_id is not None:
            self._finalize_trigger_log(
                log_id=anchor_log_id,
                trigger_context=trigger_context,
                result=result,
            )
        elif log_failure or result.status == "succeeded":
            self._write_audit_and_commit(
                app_model,
                account,
                trigger_context,
                (WorkflowTriggerStatus.SUCCEEDED if result.status == "succeeded" else WorkflowTriggerStatus.FAILED),
                result,
                celery_meta,
            )
        return result

    def _execute_with_resume_fallback(
        self,
        runtime_request: RuntimeRequest,
        *,
        app_model: Any,
        trigger_id: str,
        did_resume: bool,
        session_id: str,
        trigger_context: TriggerContext,
        start: float,
    ) -> TriggerRunResult:
        """执行一次 run;resume 可行性失败时降级新建 session 重跑一次。"""
        deadline = start + trigger_context.timeout
        try:
            return self._execute_and_consume(
                runtime_request, session_id, trigger_context, deadline, start, resumed=did_resume
            )
        except AgentServiceRunTimeoutError as exc:
            # _execute_and_consume 内已 stop(execution.run_id);此处不再重复 stop。
            return self._failed_result(session_id, "", exc, self._clock() - start)
        except AgentServiceRunError as exc:
            if not (did_resume and self._is_resume_failure(exc) and trigger_context.conversation_key):
                return self._failed_result(session_id, "", exc, self._clock() - start)
            # resume 失败:仅打 stderr 日志,降级到新建 session;平台不写归因列
            # (Claude Agent SDK 的 session transcript 已能反推 resume)。
            logger.info(
                "resume failed (%s), falling back to new session: tenant=%s trigger_id=%s key=%s",
                self._categorize_resume_failure(exc),
                app_model.tenant_id,
                trigger_id,
                trigger_context.conversation_key,
            )
            new_session_id = self._facade.create_session(runtime_request).session_id
            # 新 session 需要重新准备 run-scoped binding keys(TTL 化后旧键自然过期)。
            self._inject_login_binding(
                trigger_context,
                self._prepare_login_binding(
                    tenant_id=str(app_model.tenant_id),
                    trigger_id=trigger_id,
                    session_id=new_session_id,
                    trigger_context=trigger_context,
                ),
            )
            try:
                # 新 session 没有历史，必须重新带上提示词。
                return self._execute_and_consume(
                    runtime_request, new_session_id, trigger_context, deadline, start, resumed=False
                )
            except AgentServiceRunTimeoutError as inner_timeout:
                return self._failed_result(new_session_id, "", inner_timeout, self._clock() - start)
            except AgentServiceRunError as inner:
                return self._failed_result(new_session_id, "", inner, self._clock() - start)

    @staticmethod
    def _inject_login_binding(trigger_context: TriggerContext, audit: dict[str, Any] | None) -> None:
        if audit is not None:
            trigger_context.metadata["login_binding_inject"] = audit

    def _execute_and_consume(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        trigger_context: TriggerContext,
        deadline: float,
        start: float,
        *,
        resumed: bool,
    ) -> TriggerRunResult:
        """执行一次 run 并消费到 terminal。跟随原 run() 的核心路径。"""
        execution = self._facade.execute_run(
            runtime_request,
            session_id,
            RuntimeInput(
                client_message_id=str(uuid4()),
                text=_run_text(trigger_context, resumed=resumed),
                response_mode="blocking",
                # 不再 ephemeral=True:actor terminal 自回收(杀 CLI)与紧随其后的
                # resume(T1 并发模型)冲突 —— 回收竞态会让 next run 命中
                # closed-but-registered actor 直接 500。session 回收交回
                # registry 的 idle/stuck sweep(决策 6 修订)。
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
    def _acquire_trigger_advisory_lock(session: Session, trigger_id: str) -> Callable[[], None] | None:
        """Cross-dialect advisory lock held only for the anchor transaction.

        PostgreSQL: ``pg_advisory_xact_lock`` — transaction-scoped, auto-released
        on commit/rollback, so nothing is returned.

        MySQL: ``GET_LOCK`` — connection-scoped, so the caller MUST release it
        explicitly after the anchor commit; the returned callable does that
        (best-effort). A bounded timeout is a safety valve: on timeout it logs and
        proceeds un-serialized rather than blocking a stuck holder forever.

        Unknown dialect: best-effort no-op. The lock only guards narrow
        conversation_key → session_id allocation atomicity, never the correctness
        of a single run, so a missing lock degrades to a rare duplicate session.
        """
        digest = hashlib.sha256(f"trigger:{trigger_id}".encode()).hexdigest()
        dialect = session.get_bind().dialect.name
        if dialect == "postgresql":
            lock_id = int.from_bytes(bytes.fromhex(digest[:16]), "big", signed=True)
            session.execute(text("SELECT pg_advisory_xact_lock(:lid)"), {"lid": lock_id})
            return None
        if dialect == "mysql":
            name = digest[:60]
            # MySQL GET_LOCK is connection-scoped, not transaction-scoped: the
            # anchor commit returns the session's connection to the pool, so a
            # later ``session.execute(RELEASE_LOCK)`` would land on a *different*
            # pooled connection and never release the lock (leaking it until the
            # holder connection is recycled, which makes every concurrent trigger
            # block 30s and then proceed un-serialized). Hold a dedicated
            # connection across the commit so GET_LOCK and RELEASE_LOCK hit the
            # same connection.
            lock_conn = session.get_bind().connect()
            try:
                acquired = lock_conn.execute(
                    text("SELECT GET_LOCK(:name, :timeout)"),
                    {"name": name, "timeout": _TRIGGER_LOCK_TIMEOUT_SECONDS},
                ).scalar()
            except Exception:
                lock_conn.close()
                raise
            if acquired != 1:
                lock_conn.close()
                logger.warning(
                    "trigger advisory lock timed out for trigger_id=%s (acquired=%r); proceeding un-serialized",
                    trigger_id,
                    acquired,
                )
                return None

            def _release() -> None:
                try:
                    lock_conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                except Exception:
                    logger.warning(
                        "failed to release trigger advisory lock for trigger_id=%s",
                        trigger_id,
                        exc_info=True,
                    )
                finally:
                    lock_conn.close()

            return _release
        logger.warning("no advisory lock support for dialect=%s; skipping trigger serialization", dialect)
        return None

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
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=trigger_id,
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
        """把异常归类到短标签,只用于 worker stderr 日志,不入库。"""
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

    @staticmethod
    def _failed_generic_result(session_id: str, exc: BaseException, elapsed: float) -> TriggerRunResult:
        """非 AgentServiceRunError 族异常的归一 failed 行(决策:C 错误归一)。"""
        return TriggerRunResult(
            session_id=session_id,
            run_id="",
            status="failed",
            answer="",
            error=json.dumps(
                {"code": "unexpected_error", "type": type(exc).__name__, "message": str(exc)},
                ensure_ascii=False,
            ),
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
        """锁外一次性终态落库(无锚点路径:无连续性且 log_failure/succeeded)。

        有 conversation_key 的走锁内 RUNNING 锚点 + :meth:`_finalize_trigger_log`
        锁外回填;本条仅覆盖"first try 就成功且无需锚点"的旧行为兼容路径。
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

    def _finalize_trigger_log(
        self,
        *,
        log_id: str,
        trigger_context: TriggerContext,
        result: TriggerRunResult,
    ) -> None:
        """锁外终态回填:UPDATE 锁内 RUNNING 锚点行为 succeeded/failed。

        补充 run_id / answer / error / finished_at / elapsed_time,并把
        resume-fallback 后的最终 session_id 与 metadata(可能已带
        login_binding_inject)一并回写。
        """
        with self._session_factory.create_session() as session:
            log = session.get(WorkflowTriggerLog, log_id)
            if log is None:
                logger.warning("trigger anchor log vanished before finalize: id=%s", log_id)
                return
            log.session_id = result.session_id
            log.run_id = result.run_id or None
            log.trigger_metadata = json.dumps(trigger_context.metadata, ensure_ascii=False)
            log.trigger_data = json.dumps(trigger_context.metadata, ensure_ascii=False)
            log.outputs = json.dumps({"answer": result.answer}, ensure_ascii=False)
            log.status = (
                WorkflowTriggerStatus.SUCCEEDED if result.status == "succeeded" else WorkflowTriggerStatus.FAILED
            )
            log.error = result.error
            log.finished_at = naive_utc_now()
            log.elapsed_time = result.elapsed_time
            session.commit()

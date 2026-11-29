"""Orchestration for invoking Published Agents through the Service API."""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from typing import Any, Literal
from uuid import uuid4

from controllers.common.agent_session_wire import encode_session_event
from core.agent_sdk.application.session_runtime.contracts import RuntimeInput, RuntimeRequest, StopTarget
from core.agent_sdk.application.session_runtime.facade import AgentSessionRuntimeFacade, RuntimeRunExecution
from models.offline_login_binding import OfflineLoginBindingScope
from services.app_invocation_guardrail import AppInvocationLease
from services.offline_login_binding.crypto_service import prepare_for_run

logger = logging.getLogger(__name__)


class AgentServiceRunError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status: int = 500,
        *,
        details: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = details or {}


class AgentServiceRunTimeoutError(AgentServiceRunError):
    def __init__(self) -> None:
        super().__init__("run_timeout", "Agent run exceeded its execution deadline.", 504)


_PUBLIC_FAILURE_MESSAGES = {
    "agent_stopped": "Agent run was stopped.",
    "permission_denied": "Agent run was denied by its permission policy.",
    "run_timeout": "Agent run exceeded its execution deadline.",
    "runtime_unavailable": "Agent runtime is unavailable.",
}
_DEFAULT_PUBLIC_FAILURE_MESSAGE = "Agent run failed."

_ITERATION_DONE = object()


def iter_until(
    execution: RuntimeRunExecution,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Any]:
    """Read a synchronous control-plane stream under an absolute wall-clock deadline.

    Shared blocking consumer used by the Service API and system-triggered
    runners alike: it iterates the run's finite event stream to its terminal,
    honoring a wall-clock deadline and raising ``AgentServiceRunTimeoutError``
    on expiry. It is independent of any SSE subscriber, quota lease, or
    public-message mapping, so both call sites consume identical execution
    semantics.
    """
    results: queue.Queue[object] = queue.Queue(maxsize=1)
    cancelled = threading.Event()

    def publish(item: object) -> bool:
        while not cancelled.is_set():
            try:
                results.put(item, timeout=0.1)
                return True
            except queue.Full:
                continue
        return False

    def consume() -> None:
        try:
            for item in execution:
                if not publish(item):
                    return
        except BaseException as exc:
            publish(exc)
        finally:
            publish(_ITERATION_DONE)

    worker = threading.Thread(target=consume, name=f"agent-service-run-{execution.run_id}", daemon=True)
    worker.start()
    try:
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                raise AgentServiceRunTimeoutError()
            try:
                item = results.get(timeout=remaining)
            except queue.Empty as exc:
                raise AgentServiceRunTimeoutError() from exc
            if item is _ITERATION_DONE:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        cancelled.set()
        execution.close()
        worker.join(timeout=1.0)
        if worker.is_alive():
            logger.warning("Agent run consumer did not stop promptly run_id=%s", execution.run_id)


class AgentServiceApiService:
    def __init__(
        self,
        *,
        facade: AgentSessionRuntimeFacade,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._facade = facade
        self._clock = clock

    def create_session(self, runtime_request: RuntimeRequest) -> str:
        return self._facade.create_session(runtime_request).session_id

    def stop_run(self, runtime_request: RuntimeRequest, session_id: str, run_id: str, *, client_message_id: str) -> Any:
        return self._facade.stop(
            runtime_request,
            StopTarget(session_id=session_id, run_id=run_id),
            client_message_id=client_message_id,
        )

    def resolve_interaction(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        request_id: str,
        decision: dict[str, Any],
    ) -> dict[str, Any]:
        return self._facade.resolve_interaction(runtime_request, session_id, request_id, decision)

    def execute(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        query: str,
        *,
        response_mode: Literal["blocking", "streaming"],
        session_key: str | None = None,
    ) -> RuntimeRunExecution:
        self._mount_offline_login_bindings(runtime_request, session_id)
        return self._facade.execute_run(
            runtime_request,
            session_id,
            RuntimeInput(
                client_message_id=str(uuid4()),
                text=query,
                response_mode=response_mode,
                session_key=session_key,
            ),
        )

    @staticmethod
    def _mount_offline_login_bindings(runtime_request: RuntimeRequest, session_id: str) -> None:
        """M3（service-api TRD §7）：Service API run 前把 (tenant, app) 下全部 active
        绑定解 KEK 写入 run-scoped Redis 键（``run_binding`` + per-domain ``login_state``）。

        契约：**任何失败仅记日志、不阻塞 run**（业务保底）；``authenticated_app_id``
        缺失时静默跳过（非 Service API 形态不可能到这里，防御兜底）；
        无 binding 时 ``prepare_for_run`` 自身返回 ok=False，不视为错误。
        """
        app_id = getattr(runtime_request.principal, "authenticated_app_id", None)
        if not app_id:
            return
        tenant_id = runtime_request.principal.tenant_id
        try:
            prep = prepare_for_run(
                tenant_id=tenant_id,
                scope_type=OfflineLoginBindingScope.SERVICE_API,
                scope_id=app_id,
                session_id=session_id,
            )
        except Exception:
            logger.exception(
                "service_api login binding prepare failed tenant_id=%s app_id=%s session_id=%s",
                tenant_id,
                app_id,
                session_id,
            )
            return
        if prep.skipped:
            logger.warning(
                "service_api login binding skipped tenant_id=%s app_id=%s session_id=%s binding_ids=%s",
                tenant_id,
                app_id,
                session_id,
                [s.binding_id for s in prep.skipped],
            )

    def run_streaming(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        query: str,
        *,
        lease: AppInvocationLease | None = None,
        session_key: str | None = None,
    ) -> Iterator[str]:
        try:
            execution = self.execute(
                runtime_request, session_id, query, response_mode="streaming", session_key=session_key
            )
        except Exception:
            if lease is not None:
                lease.release()
            raise

        def stream() -> Iterator[str]:
            terminal_seen = False
            if lease is not None:
                lease.start_refresh()
            try:
                for item in execution:
                    if item.kind == "heartbeat":
                        if item.data:
                            yield item.data
                        continue
                    if item.event is not None:
                        terminal_seen = terminal_seen or item.event.type == "terminal"
                        payload = encode_session_event(item.event)
                        if item.event.type == "terminal" and item.event.payload.get("code") != "completed":
                            code = str(item.event.payload.get("code", ""))
                            logger.warning(
                                "Agent streaming run reached failure terminal "
                                "session_id=%s run_id=%s code=%s status=%s",
                                session_id,
                                execution.run_id,
                                code,
                                item.event.payload.get("status", 500),
                                extra={"terminal_payload": item.event.payload},
                            )
                            payload["message"] = self._public_failure_message(code)
                        yield self._sse_frame(payload)
                if not terminal_seen:
                    yield self._sse_frame(
                        {
                            "event": "error",
                            "session_id": session_id,
                            "run_id": execution.run_id,
                            "code": "runtime_unavailable",
                            "status": 409,
                            "message": "Agent runtime stream ended before a terminal event.",
                        }
                    )
            except Exception as exc:
                known_error = isinstance(exc, AgentServiceRunError)
                code = exc.code if known_error else "agent_run_error"
                status = exc.status if known_error else 500
                logger.exception(
                    "Agent streaming run failed session_id=%s run_id=%s code=%s status=%s",
                    session_id,
                    execution.run_id,
                    code,
                    status,
                )
                yield self._sse_frame(
                    {
                        "event": "error",
                        "session_id": session_id,
                        "run_id": execution.run_id,
                        "code": code,
                        "status": status,
                        "message": self._public_failure_message(code),
                    }
                )
            finally:
                execution.close()
                if lease is not None:
                    lease.release()

        return stream()

    def run_blocking(
        self,
        runtime_request: RuntimeRequest,
        session_id: str,
        query: str,
        *,
        timeout: float,
        lease: AppInvocationLease | None = None,
        session_key: str | None = None,
    ) -> dict[str, Any]:
        deadline = self._clock() + timeout
        try:
            execution = self.execute(
                runtime_request, session_id, query, response_mode="blocking", session_key=session_key
            )
        except Exception:
            if lease is not None:
                lease.release()
            raise
        answer: list[str] = []
        if lease is not None:
            lease.start_refresh()
        try:
            for item in self._iterate_until(execution, deadline):
                event = item.event
                if event is None:
                    continue
                if event.type == "text":
                    answer.append(str(event.payload.get("answer", "")))
                elif event.type == "terminal":
                    code = str(event.payload.get("code", "runtime_error"))
                    if code != "completed":
                        logger.warning(
                            "Agent blocking run reached failure terminal session_id=%s run_id=%s code=%s status=%s",
                            session_id,
                            execution.run_id,
                            code,
                            event.payload.get("status", 500),
                            extra={"terminal_payload": event.payload},
                        )
                        raise AgentServiceRunError(
                            code,
                            self._public_failure_message(code),
                            int(event.payload.get("status", 500)),
                            details=event.payload,
                        )
                    metadata = {key: value for key, value in event.payload.items() if key != "code"}
                    return {
                        "event": "message_end",
                        "session_id": session_id,
                        "run_id": execution.run_id,
                        "answer": "".join(answer),
                        "metadata": metadata,
                    }
            raise AgentServiceRunError("runtime_unavailable", "Agent run ended without a terminal event.", 409)
        except AgentServiceRunTimeoutError:
            try:
                self._stop_timed_out_run(runtime_request, session_id, execution.run_id)
            except Exception:
                logger.exception(
                    "Failed to stop timed-out Agent run session_id=%s run_id=%s",
                    session_id,
                    execution.run_id,
                )
            raise
        finally:
            execution.close()
            if lease is not None:
                lease.release()

    def _iterate_until(self, execution: RuntimeRunExecution, deadline: float) -> Iterator[Any]:
        """Read a synchronous control-plane stream under an absolute wall-clock deadline."""
        return iter_until(execution, deadline, self._clock)

    @staticmethod
    def _public_failure_message(code: str) -> str:
        return _PUBLIC_FAILURE_MESSAGES.get(code, _DEFAULT_PUBLIC_FAILURE_MESSAGE)

    @staticmethod
    def _sse_frame(payload: Mapping[str, Any]) -> str:
        return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n"

    def _stop_timed_out_run(self, request: RuntimeRequest, session_id: str, run_id: str) -> None:
        self._facade.stop(
            request,
            StopTarget(session_id=session_id, run_id=run_id),
            client_message_id=str(uuid4()),
        )

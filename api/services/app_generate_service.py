from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy.orm import Session

from configs import dify_config
from core.app.entities.app_invoke_entities import InvokeFrom
from core.app.features.rate_limiting import RateLimit
from enums.quota_type import QuotaType
from extensions.otel import AppGenerateHandler, trace_span
from models.model import Account, App, EndUser
from models.workflow import Workflow, WorkflowRun
from services.errors.app import QuotaExceededError
from services.errors.llm import InvokeRateLimitError
from services.quota_service import QuotaService, unlimited

logger = logging.getLogger(__name__)

SSE_TASK_START_FALLBACK_MS = 200


class AppGenerateService:
    @staticmethod
    def _build_streaming_task_on_subscribe(start_task: Callable[[], None]) -> Callable[[], None]:
        """
        Build a subscription callback that coordinates when the background task starts.

        - streams transport: start immediately (events are durable; late subscribers can replay).
        - pubsub/sharded transport: start on first subscribe, with a short fallback timer so the task
          still runs if the client never connects.
        """
        started = False
        lock = threading.Lock()

        def _try_start() -> bool:
            nonlocal started
            with lock:
                if started:
                    return True
                try:
                    start_task()
                except Exception:
                    logger.exception("Failed to enqueue streaming task")
                    return False
                started = True
                return True

        channel_type = dify_config.PUBSUB_REDIS_CHANNEL_TYPE
        if channel_type == "streams":
            # With Redis Streams, we can safely start right away; consumers can read past events.
            _try_start()

            # Keep return type Callable[[], None] consistent while allowing an extra (no-op) call.
            def _on_subscribe_streams() -> None:
                _try_start()

            return _on_subscribe_streams

        # Pub/Sub modes (at-most-once): subscribe-gated start with a tiny fallback.
        timer = threading.Timer(SSE_TASK_START_FALLBACK_MS / 1000.0, _try_start)
        timer.daemon = True
        timer.start()

        def _on_subscribe() -> None:
            if _try_start():
                timer.cancel()

        return _on_subscribe

    @classmethod
    @trace_span(AppGenerateHandler)
    def generate(
        cls,
        app_model: App,
        user: Account | EndUser,
        args: Mapping[str, Any],
        invoke_from: InvokeFrom,
        *,
        session: Session,
        streaming: bool = True,
        root_node_id: str | None = None,
    ):
        """
        App Content Generate
        :param app_model: app model
        :param user: user
        :param args: args
        :param invoke_from: invoke from
        :param streaming: streaming
        :return:
        """
        return cls._run_with_guardrails(
            app_model=app_model,
            streaming=streaming,
            action=lambda rate_limit, request_id: cls._dispatch_generate(
                app_model=app_model,
                user=user,
                args=args,
                invoke_from=invoke_from,
                streaming=streaming,
                root_node_id=root_node_id,
                session=session,
                rate_limit=rate_limit,
                request_id=request_id,
            ),
        )

    @classmethod
    def _run_with_guardrails(
        cls,
        *,
        app_model: App,
        streaming: bool,
        action: Callable[[RateLimit, str], Any],
    ):
        quota_charge = unlimited()
        if dify_config.BILLING_ENABLED:
            try:
                quota_charge = QuotaService.reserve(QuotaType.WORKFLOW, app_model.tenant_id)
            except QuotaExceededError:
                raise InvokeRateLimitError(f"Workflow execution quota limit reached for tenant {app_model.tenant_id}")

        # app level rate limiter
        max_active_request = cls._get_max_active_requests(app_model)
        rate_limit = RateLimit(app_model.id, max_active_request)
        request_id = RateLimit.gen_request_key()
        try:
            request_id = rate_limit.enter(request_id)
            quota_charge.commit()
            return action(rate_limit, request_id)
        except Exception:
            quota_charge.refund()
            if streaming:
                rate_limit.exit(request_id)
            raise
        finally:
            if not streaming:
                rate_limit.exit(request_id)

    @classmethod
    def _dispatch_generate(
        cls,
        *,
        app_model: App,
        user: Account | EndUser,
        args: Mapping[str, Any],
        invoke_from: InvokeFrom,
        streaming: bool,
        root_node_id: str | None,
        session: Session,
        rate_limit: RateLimit,
        request_id: str,
    ):
        raise NotImplementedError("Workflow engine removed")

    @staticmethod
    def _get_max_active_requests(app: App) -> int:
        """
        Get the maximum number of active requests allowed for an app.

        Returns the smaller value between app's custom limit and global config limit.
        A value of 0 means infinite (no limit).

        Args:
            app: The App model instance

        Returns:
            The maximum number of active requests allowed
        """
        app_limit = app.max_active_requests or dify_config.APP_DEFAULT_ACTIVE_REQUESTS
        config_limit = dify_config.APP_MAX_ACTIVE_REQUESTS

        # Filter out infinite (0) values and return the minimum, or 0 if both are infinite
        limits = [limit for limit in [app_limit, config_limit] if limit > 0]
        return min(limits) if limits else 0

    @classmethod
    def generate_single_iteration(
        cls,
        app_model: App,
        user: Account,
        node_id: str,
        args: Any,
        *,
        session: Session,
        streaming: bool = True,
    ):
        raise NotImplementedError("Workflow engine removed")

    @classmethod
    def generate_single_loop(
        cls,
        app_model: App,
        user: Account,
        node_id: str,
        args: Any,
        *,
        session: Session,
        streaming: bool = True,
    ):
        raise NotImplementedError("Workflow engine removed")

    @classmethod
    def _get_workflow(
        cls,
        app_model: App,
        invoke_from: InvokeFrom,
        workflow_id: str | None = None,
        *,
        session: Session,
    ) -> Workflow:
        raise NotImplementedError("Workflow engine removed")

    @classmethod
    def get_response_generator(
        cls,
        app_model: App,
        workflow_run: WorkflowRun,
    ):
        raise NotImplementedError("Workflow engine removed")

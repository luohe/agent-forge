import logging
import secrets
from collections.abc import Callable
from typing import Any, TypedDict

import orjson
from flask import request
from sqlalchemy import select
from sqlalchemy.orm import Session
from werkzeug.exceptions import RequestEntityTooLarge

from configs import dify_config
from enums.quota_type import QuotaType
from extensions.ext_database import db
from models.enums import AppTriggerStatus, AppTriggerType
from models.model import App
from models.trigger import AppTrigger, WorkflowWebhookTrigger
from services.errors.app import QuotaExceededError
from services.trigger.app_trigger_service import AppTriggerService

logger = logging.getLogger(__name__)


class RawWebhookDataDict(TypedDict):
    method: str
    headers: dict[str, str]
    query_params: dict[str, str]
    body: dict[str, Any]


class WebhookService:
    """Service for handling webhook operations."""

    __WEBHOOK_NODE_CACHE_KEY__ = "webhook_nodes"
    MAX_WEBHOOK_NODES_PER_WORKFLOW = 5  # Maximum allowed webhook nodes per workflow

    @classmethod
    def get_webhook_trigger(cls, webhook_id: str, is_debug: bool = False) -> tuple[WorkflowWebhookTrigger, App]:
        """Resolve the webhook trigger record and its owning app.

        The legacy workflow-graph node config lookup is gone along with
        ``WorkflowWebhookTrigger.node_id``; the trigger source rebuilds its own
        validation/response config. This method only returns the trigger and app
        needed to construct the system principal.

        Args:
            webhook_id: The webhook ID to look up
            is_debug: If True, skip the trigger enabled status check

        Raises:
            QuotaExceededError: If the app trigger is rate limited
            ValueError: If webhook not found, app trigger not found, trigger disabled, or app not found
        """
        with Session(db.engine) as session:
            webhook_trigger = session.scalar(
                select(WorkflowWebhookTrigger).where(WorkflowWebhookTrigger.webhook_id == webhook_id).limit(1)
            )
            if not webhook_trigger:
                raise ValueError(f"Webhook not found: {webhook_id}")

            if not is_debug:
                app_trigger = session.scalar(
                    select(AppTrigger)
                    .where(
                        AppTrigger.tenant_id == webhook_trigger.tenant_id,
                        AppTrigger.app_id == webhook_trigger.app_id,
                        AppTrigger.trigger_type == AppTriggerType.WEBHOOK,
                    )
                    .limit(1)
                )

                if not app_trigger:
                    raise ValueError(f"App trigger not found for webhook {webhook_id}")

                if app_trigger.status == AppTriggerStatus.RATE_LIMITED:
                    raise QuotaExceededError(
                        feature=QuotaType.TRIGGER.value,
                        tenant_id=webhook_trigger.tenant_id,
                        required=1,
                    )

                if app_trigger.status != AppTriggerStatus.ENABLED:
                    raise ValueError(f"Webhook trigger is disabled for webhook {webhook_id}")

            app = session.scalar(
                select(App)
                .where(
                    App.tenant_id == webhook_trigger.tenant_id,
                    App.id == webhook_trigger.app_id,
                )
                .limit(1)
            )
            if not app:
                raise ValueError(f"App not found for webhook {webhook_id}")

            return webhook_trigger, app

    @classmethod
    def extract_webhook_data(cls, webhook_trigger: WorkflowWebhookTrigger) -> RawWebhookDataDict:
        """Extract raw data from incoming webhook request without type conversion.

        Binary file uploads are not supported; only text/form/json bodies are
        handed to the Agent.

        Args:
            webhook_trigger: The webhook trigger object (kept for signature parity)

        Returns:
            dict[str, Any]: Raw webhook data containing:
                - method: HTTP method
                - headers: Request headers
                - query_params: Query parameters as strings
                - body: Request body (varies by content type; JSON parsing errors raise ValueError)
        """
        cls._validate_content_length()

        data: RawWebhookDataDict = {
            "method": request.method,
            "headers": dict(request.headers),
            "query_params": dict(request.args),
            "body": {},
        }

        # Extract and normalize content type
        content_type = cls._extract_content_type(dict(request.headers))

        # Route to appropriate extractor based on content type
        extractors: dict[str, Callable[[], dict[str, Any]]] = {
            "application/json": cls._extract_json_body,
            "application/x-www-form-urlencoded": cls._extract_form_body,
            "multipart/form-data": cls._extract_form_body,
            "application/octet-stream": cls._extract_text_body,
            "text/plain": cls._extract_text_body,
        }

        extractor = extractors.get(content_type)
        if not extractor:
            # Default to text/plain for unknown content types
            logger.warning("Unknown Content-Type: %s, treating as text/plain", content_type)
            extractor = cls._extract_text_body

        data["body"] = extractor()
        return data

    @classmethod
    def _validate_content_length(cls) -> None:
        """Validate request content length against maximum allowed size."""
        content_length = request.content_length
        if content_length and content_length > dify_config.WEBHOOK_REQUEST_BODY_MAX_SIZE:
            raise RequestEntityTooLarge(
                f"Webhook request too large: {content_length} bytes exceeds maximum allowed size "
                f"of {dify_config.WEBHOOK_REQUEST_BODY_MAX_SIZE} bytes"
            )

    @classmethod
    def _extract_json_body(cls) -> dict[str, Any]:
        """Extract JSON body from request.

        Returns:
            dict[str, Any]: Parsed JSON content

        Raises:
            ValueError: If JSON parsing fails
        """
        raw_body = request.get_data(cache=True)
        if not raw_body or raw_body.strip() == b"":
            return {}

        try:
            body = orjson.loads(raw_body)
        except orjson.JSONDecodeError as exc:
            logger.warning("Failed to parse JSON body: %s", exc)
            raise ValueError(f"Invalid JSON body: {exc}") from exc
        return body

    @classmethod
    def _extract_form_body(cls) -> dict[str, Any]:
        """Extract form-urlencoded body from request as key-value pairs."""
        return dict(request.form)

    @classmethod
    def _extract_text_body(cls) -> dict[str, Any]:
        """Extract text/plain body from request.

        Returns:
            dict[str, Any]: Dict with 'raw' key containing text content
        """
        try:
            body = {"raw": request.get_data(as_text=True)}
        except Exception:
            logger.warning("Failed to extract text body")
            body = {"raw": ""}
        return body

    @classmethod
    def _extract_content_type(cls, headers: dict[str, Any]) -> str:
        """Extract and normalize content-type from headers.

        Args:
            headers: Request headers dictionary

        Returns:
            str: Normalized content-type (main type without parameters)
        """
        content_type = headers.get("Content-Type", "").lower()
        if not content_type:
            content_type = headers.get("content-type", "application/json").lower()
        # Extract the main content type (ignore parameters like boundary)
        return content_type.split(";")[0].strip()

    @classmethod
    def trigger_workflow_execution(
        cls, webhook_trigger: WorkflowWebhookTrigger, webhook_data: RawWebhookDataDict, *, app: App
    ) -> None:
        """Dispatch the webhook run to a Celery task and return immediately.

        The controller already validated the trigger (existence / enabled /
        rate-limit) and extracted ``webhook_data`` before calling here. This method
        hands the trigger identity and the extracted payload over to
        ``run_webhook_trigger`` on the ``triggered_workflow_dispatcher`` queue; the
        Agent run and its audit write happen in the worker. The HTTP request does
        not wait for the run to finish.
        """
        from tasks.webhook_tasks import run_webhook_trigger

        run_webhook_trigger.delay(
            webhook_id=webhook_trigger.webhook_id,
            body=webhook_data.get("body") or {},
            query_params=webhook_data.get("query_params") or {},
        )

    @classmethod
    def generate_webhook_id(cls) -> str:
        """
        Generate unique 24-character webhook ID

        Deduplication is not needed, DB already has unique constraint on webhook_id.
        """
        # Generate 24-character random string
        return secrets.token_urlsafe(18)[:24]  # token_urlsafe gives base64url, take first 24 chars

    @classmethod
    def create_webhook_trigger(
        cls, *, app_id: str, tenant_id: str, created_by: str, prompt: str, title: str = "", session: Session
    ) -> WorkflowWebhookTrigger:
        """Create a webhook trigger and its backing ``AppTrigger`` status row.

        Generates a unique ``webhook_id``, persists the ``WorkflowWebhookTrigger``,
        and writes an ``AppTrigger`` (``trigger_type=WEBHOOK``, ``status=ENABLED``)
        so the enable/disable surface and the runtime ``get_webhook_trigger`` gate
        share the same authority row. Both rows are flushed on the caller's session;
        the caller commits.

        ``prompt`` is the user-authored instruction fed to the Agent on trigger; it is
        mandatory at the caller boundary. ``title`` is the user-authored trigger title
        (falls back to ``webhook_id`` when empty, mirroring schedules).

        Args:
            app_id: Owning app
            tenant_id: Owning tenant
            created_by: Current account ID
            prompt: Agent instruction text
            title: User-authored trigger title
            session: Transaction session the caller owns

        Returns:
            The persisted ``WorkflowWebhookTrigger`` (with ``webhook_url`` cached property).
        """
        webhook_id = cls.generate_webhook_id()
        webhook_trigger = WorkflowWebhookTrigger(
            app_id=app_id,
            tenant_id=tenant_id,
            webhook_id=webhook_id,
            prompt=prompt,
            created_by=created_by,
        )
        session.add(webhook_trigger)
        session.flush()

        AppTriggerService.create_trigger(
            tenant_id=tenant_id,
            app_id=app_id,
            trigger_type=AppTriggerType.WEBHOOK,
            title=title or webhook_id,
            source_id=webhook_trigger.id,
            status=AppTriggerStatus.ENABLED,
            session=session,
        )
        return webhook_trigger

    @classmethod
    def update_webhook_trigger(
        cls, *, webhook_id: str, app_id: str, tenant_id: str, prompt: str | None, title: str | None, session: Session
    ) -> WorkflowWebhookTrigger:
        """Update an existing webhook trigger's prompt/title, scoped to tenant+app.

        The ``webhook_id`` here is the ``WorkflowWebhookTrigger.id`` (the ``StringUUID``
        primary key that ``AppTrigger.source_id`` points at). ``prompt``/``title`` are
        optional partial updates (None leaves the field unchanged). The title lives on
        the backing ``AppTrigger`` row (mirroring schedules); prompt lives on the source row.

        Raises:
            ValueError: If the webhook trigger is not found under the owning tenant/app.
        """
        webhook_trigger = session.scalar(
            select(WorkflowWebhookTrigger).where(
                WorkflowWebhookTrigger.id == webhook_id,
                WorkflowWebhookTrigger.app_id == app_id,
                WorkflowWebhookTrigger.tenant_id == tenant_id,
            )
        )
        if webhook_trigger is None:
            raise ValueError(f"Webhook trigger not found: {webhook_id}")

        if prompt is not None:
            webhook_trigger.prompt = prompt

        if title is not None:
            trigger = session.scalar(
                select(AppTrigger).where(
                    AppTrigger.source_id == webhook_id,
                    AppTrigger.trigger_type == AppTriggerType.WEBHOOK,
                    AppTrigger.app_id == app_id,
                )
            )
            if trigger is not None:
                trigger.title = title

        session.flush()
        return webhook_trigger

    @classmethod
    def delete_webhook_trigger(
        cls, *, webhook_id: str, app_id: str, tenant_id: str, session: Session
    ) -> bool:
        """Delete a webhook trigger row and its backing ``AppTrigger`` status row.

        The ``webhook_id`` here is the ``WorkflowWebhookTrigger.id`` (the ``StringUUID``
        primary key that ``AppTrigger.source_id`` points at), not the 24-char URL slug
        stored in ``webhook_id``. Both rows are scoped to the owning tenant and app; the
        caller owns the transaction and commits.

        Returns:
            True if the webhook row was found and deleted, False otherwise.
        """
        webhook = session.scalar(
            select(WorkflowWebhookTrigger).where(
                WorkflowWebhookTrigger.id == webhook_id,
                WorkflowWebhookTrigger.tenant_id == tenant_id,
                WorkflowWebhookTrigger.app_id == app_id,
            )
        )
        if not webhook:
            return False

        trigger = session.scalar(
            select(AppTrigger).where(
                AppTrigger.tenant_id == tenant_id,
                AppTrigger.app_id == app_id,
                AppTrigger.trigger_type == AppTriggerType.WEBHOOK,
                AppTrigger.source_id == webhook_id,
            )
        )
        if trigger is not None:
            session.delete(trigger)
        session.delete(webhook)
        session.flush()
        return True

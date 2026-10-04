import json
import logging
import mimetypes
import secrets
from collections.abc import Callable, Mapping
from typing import Any, TypedDict

import orjson
from flask import request
from sqlalchemy import select
from sqlalchemy.orm import Session
from werkzeug.datastructures import FileStorage
from werkzeug.exceptions import RequestEntityTooLarge

from configs import dify_config
from core.app.file_access import DatabaseFileAccessController
from core.db.session_factory import session_factory
from core.tools.tool_file_manager import ToolFileManager
from enums.quota_type import QuotaType
from extensions.ext_database import db
from factories import file_factory
from graphon.file import FileTransferMethod
from libs.datetime_utils import naive_utc_now
from models.enums import AppTriggerStatus, AppTriggerType
from models.model import App
from models.trigger import AppTrigger, WorkflowWebhookTrigger
from services.agent_runtime_composition import build_system_triggered_session_service
from services.errors.app import QuotaExceededError
from services.system_triggered_session_service import (
    TriggerContext,
    TriggerRunResult,
    _resolve_tenant_owner,
)
from services.trigger.app_trigger_service import AppTriggerService

try:
    import magic
except ImportError:
    magic = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)
_file_access_controller = DatabaseFileAccessController()


class RawWebhookDataDict(TypedDict):
    method: str
    headers: dict[str, str]
    query_params: dict[str, str]
    body: dict[str, Any]
    files: dict[str, Any]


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

        Args:
            webhook_trigger: The webhook trigger object for file processing context

        Returns:
            dict[str, Any]: Raw webhook data containing:
                - method: HTTP method
                - headers: Request headers
                - query_params: Query parameters as strings
                - body: Request body (varies by content type; JSON parsing errors raise ValueError)
                - files: Uploaded files (if any)
        """
        cls._validate_content_length()

        data: RawWebhookDataDict = {
            "method": request.method,
            "headers": dict(request.headers),
            "query_params": dict(request.args),
            "body": {},
            "files": {},
        }

        # Extract and normalize content type
        content_type = cls._extract_content_type(dict(request.headers))

        # Route to appropriate extractor based on content type
        extractors: dict[str, Callable[[], tuple[dict[str, Any], dict[str, Any]]]] = {
            "application/json": cls._extract_json_body,
            "application/x-www-form-urlencoded": cls._extract_form_body,
            "multipart/form-data": lambda: cls._extract_multipart_body(webhook_trigger),
            "application/octet-stream": lambda: cls._extract_octet_stream_body(webhook_trigger),
            "text/plain": cls._extract_text_body,
        }

        extractor = extractors.get(content_type)
        if not extractor:
            # Default to text/plain for unknown content types
            logger.warning("Unknown Content-Type: %s, treating as text/plain", content_type)
            extractor = cls._extract_text_body

        # Extract body and files
        body_data, files_data = extractor()
        data["body"] = body_data
        data["files"] = files_data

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
    def _extract_json_body(cls) -> tuple[dict[str, Any], dict[str, Any]]:
        """Extract JSON body from request.

        Returns:
            tuple: (body_data, files_data) where:
                - body_data: Parsed JSON content
                - files_data: Empty dict (JSON requests don't contain files)

        Raises:
            ValueError: If JSON parsing fails
        """
        raw_body = request.get_data(cache=True)
        if not raw_body or raw_body.strip() == b"":
            return {}, {}

        try:
            body = orjson.loads(raw_body)
        except orjson.JSONDecodeError as exc:
            logger.warning("Failed to parse JSON body: %s", exc)
            raise ValueError(f"Invalid JSON body: {exc}") from exc
        return body, {}

    @classmethod
    def _extract_form_body(cls) -> tuple[dict[str, Any], dict[str, Any]]:
        """Extract form-urlencoded body from request.

        Returns:
            tuple: (body_data, files_data) where:
                - body_data: Form data as key-value pairs
                - files_data: Empty dict (form-urlencoded requests don't contain files)
        """
        return dict(request.form), {}

    @classmethod
    def _extract_multipart_body(cls, webhook_trigger: WorkflowWebhookTrigger) -> tuple[dict[str, Any], dict[str, Any]]:
        """Extract multipart/form-data body and files from request.

        Args:
            webhook_trigger: Webhook trigger for file processing context

        Returns:
            tuple: (body_data, files_data) where:
                - body_data: Form data as key-value pairs
                - files_data: Processed file objects indexed by field name
        """
        body = dict(request.form)
        files = cls._process_file_uploads(request.files, webhook_trigger) if request.files else {}
        return body, files

    @classmethod
    def _extract_octet_stream_body(
        cls, webhook_trigger: WorkflowWebhookTrigger
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Extract binary data as file from request.

        Args:
            webhook_trigger: Webhook trigger for file processing context

        Returns:
            tuple: (body_data, files_data) where:
                - body_data: Dict with 'raw' key containing file object or None
                - files_data: Empty dict
        """
        try:
            file_content = request.get_data()
            if file_content:
                mimetype = cls._detect_binary_mimetype(file_content)
                file_obj = cls._create_file_from_binary(file_content, mimetype, webhook_trigger)
                return {"raw": file_obj.to_dict()}, {}
            else:
                return {"raw": None}, {}
        except Exception:
            logger.exception("Failed to process octet-stream data")
            return {"raw": None}, {}

    @classmethod
    def _extract_text_body(cls) -> tuple[dict[str, Any], dict[str, Any]]:
        """Extract text/plain body from request.

        Returns:
            tuple: (body_data, files_data) where:
                - body_data: Dict with 'raw' key containing text content
                - files_data: Empty dict (text requests don't contain files)
        """
        try:
            body = {"raw": request.get_data(as_text=True)}
        except Exception:
            logger.warning("Failed to extract text body")
            body = {"raw": ""}
        return body, {}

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

    @staticmethod
    def _detect_binary_mimetype(file_content: bytes) -> str:
        """Guess MIME type for binary payloads using python-magic when available."""
        if magic is not None:
            try:
                detected = magic.from_buffer(file_content[:1024], mime=True)
                if detected:
                    return detected
            except Exception:
                logger.debug("python-magic detection failed for octet-stream payload")
        return "application/octet-stream"

    @classmethod
    def _process_file_uploads(
        cls, files: Mapping[str, FileStorage], webhook_trigger: WorkflowWebhookTrigger
    ) -> dict[str, Any]:
        """Process file uploads using ToolFileManager.

        Args:
            files: Flask request files object containing uploaded files
            webhook_trigger: Webhook trigger for tenant and user context

        Returns:
            dict[str, Any]: Processed file objects indexed by field name
        """
        processed_files = {}

        for name, file in files.items():
            if file and file.filename:
                try:
                    file_content = file.stream.read()
                    mimetype = file.content_type or mimetypes.guess_type(file.filename)[0] or "application/octet-stream"
                    file_obj = cls._create_file_from_binary(file_content, mimetype, webhook_trigger)
                    processed_files[name] = file_obj.to_dict()
                except Exception:
                    logger.exception("Failed to process file upload '%s'", name)
                    # Continue processing other files

        return processed_files

    @classmethod
    def _create_file_from_binary(
        cls, file_content: bytes, mimetype: str, webhook_trigger: WorkflowWebhookTrigger
    ) -> Any:
        """Create a file object from binary content using ToolFileManager.

        Args:
            file_content: The binary content of the file
            mimetype: The MIME type of the file
            webhook_trigger: Webhook trigger for tenant and user context

        Returns:
            Any: A file object built from the binary content
        """
        tool_file_manager = ToolFileManager()

        # Create file using ToolFileManager
        tool_file = tool_file_manager.create_file_by_raw(
            user_id=webhook_trigger.created_by,
            tenant_id=webhook_trigger.tenant_id,
            conversation_id=None,
            file_binary=file_content,
            mimetype=mimetype,
        )

        # Build File object
        mapping = {
            "tool_file_id": tool_file.id,
            "transfer_method": FileTransferMethod.TOOL_FILE.value,
        }
        return file_factory.build_from_mapping(
            mapping=mapping,
            tenant_id=webhook_trigger.tenant_id,
            access_controller=_file_access_controller,
        )

    @classmethod
    def trigger_workflow_execution(
        cls, webhook_trigger: WorkflowWebhookTrigger, webhook_data: RawWebhookDataDict, *, app: App
    ) -> TriggerRunResult:
        """Resolve the tenant owner and run one session via the shared bridge.

        The controller already resolved ``app`` (via ``get_webhook_trigger``); this
        method resolves the tenant owner inside one short DB session, builds the
        ``TriggerContext`` (webhook payload as business text, webhook identifiers as
        metadata), and hands the bridge a synchronous blocking run. No Celery
        delivery is involved, so ``celery_meta`` stays ``None``.
        """
        with session_factory.create_session() as session:
            owner = _resolve_tenant_owner(session, app.tenant_id)

        context = TriggerContext(
            trigger_type="webhook",
            text=json.dumps(webhook_data, ensure_ascii=False),
            metadata={
                "webhook_id": webhook_trigger.webhook_id,
                "method": webhook_data.get("method", ""),
                "content_type": webhook_data.get("headers", {}).get("Content-Type", ""),
                "triggered_at": naive_utc_now().isoformat(),
            },
            session_id=None,
            timeout=dify_config.WEBHOOK_TRIGGER_TIMEOUT,
        )

        return build_system_triggered_session_service().run(app, owner, context, celery_meta=None)

    @classmethod
    def generate_webhook_response(cls, result: TriggerRunResult) -> tuple[dict[str, Any], int]:
        """Map a bridge run result to a synchronous HTTP response.

        Succeeded runs return 200 with the answer and session identifiers; a failed
        run returns 500 carrying the terminal error payload. No node configuration is
        involved.
        """
        if result.status == "succeeded":
            body = {
                "status": "success",
                "answer": result.answer,
                "session_id": result.session_id,
                "run_id": result.run_id,
            }
            return body, 200

        return {"status": "failed", "error": result.error}, 500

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
        cls, *, app_id: str, tenant_id: str, created_by: str, session: Session
    ) -> WorkflowWebhookTrigger:
        """Create a webhook trigger and its backing ``AppTrigger`` status row.

        Generates a unique ``webhook_id``, persists the ``WorkflowWebhookTrigger``,
        and writes an ``AppTrigger`` (``trigger_type=WEBHOOK``, ``status=ENABLED``)
        so the enable/disable surface and the runtime ``get_webhook_trigger`` gate
        share the same authority row. Both rows are flushed on the caller's session;
        the caller commits.

        Args:
            app_id: Owning app
            tenant_id: Owning tenant
            created_by: Current account ID
            session: Transaction session the caller owns

        Returns:
            The persisted ``WorkflowWebhookTrigger`` (with ``webhook_url`` cached property).
        """
        webhook_id = cls.generate_webhook_id()
        webhook_trigger = WorkflowWebhookTrigger(
            app_id=app_id,
            tenant_id=tenant_id,
            webhook_id=webhook_id,
            created_by=created_by,
        )
        session.add(webhook_trigger)
        session.flush()

        AppTriggerService.create_trigger(
            tenant_id=tenant_id,
            app_id=app_id,
            trigger_type=AppTriggerType.WEBHOOK,
            title=webhook_id,
            source_id=webhook_trigger.id,
            status=AppTriggerStatus.ENABLED,
            session=session,
        )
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

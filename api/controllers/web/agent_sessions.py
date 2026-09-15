"""Published Web transport for the shared Agent Session Runtime.

End users reach a published Agent through the Web API (``WebApiResource`` decodes
the app + end-user from the passport). Each entry maps the authenticated App and
EndUser into a ``role=PUBLISHED`` runtime request and enters the shared facade.

Runtime faults are translated to HTTP at this boundary. Existence is never leaked:
an unpublished Agent (``AgentNotPublished``) and a nonexistent/unauthorized one
(``RuntimeTargetNotFound``) both collapse to the same ``404 Agent not found`` — an
end user cannot tell a real-but-unpublished app_id from one that does not exist.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Literal
from uuid import UUID

from flask import Response, request, stream_with_context
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import NotFound

from controllers.common.agent_session_wire import encode_session_event
from controllers.web import web_ns
from controllers.web.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    ApprovalAuthorityTransferredHTTPError,
    InteractionAlreadyResolvedHTTPError,
    InteractionNotFoundHTTPError,
    RuntimeControlRejectedHTTPError,
    UnsupportedAttachmentHTTPError,
)
from controllers.web.wraps import WebApiResource
from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
    ApprovalAuthorityTransferred,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    InteractionAlreadyResolved,
    InteractionNotFound,
    RuntimeControlRejected,
    RuntimeTargetNotFound,
    UnsupportedAttachment,
)
from core.agent_sdk.permission_modes import SessionPermissionMode
from models import App, EndUser

_MAX_ATTACHMENT_UPLOAD_BYTES = 15 * 1024 * 1024


def _read_upload_with_limit(uploaded) -> bytes:
    content = uploaded.stream.read(_MAX_ATTACHMENT_UPLOAD_BYTES + 1)
    if len(content) > _MAX_ATTACHMENT_UPLOAD_BYTES:
        from controllers.web.error import WorkspaceOperationTooLargeHTTPError

        raise WorkspaceOperationTooLargeHTTPError()
    return content


class PublishedAttachmentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    reference: str
    name: str | None = None
    media_type: str | None = None
    metadata: dict = Field(default_factory=dict)


class PublishedMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    text: str = ""
    attachments: list[PublishedAttachmentPayload] = Field(default_factory=list)
    upload_ids: list[str] = Field(default_factory=list)
    metadata: dict = Field(default_factory=dict)


class PublishedStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    run_id: str | None = None


class PublishedResolveInteractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    behavior: str
    updated_input: dict | None = None
    permission_mode: Literal["default", "acceptEdits"] | None = None
    message: str = ""
    interrupt: bool = False


class PublishedSessionPermissionModePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    mode: SessionPermissionMode


class PublishedModelPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    model: str | None = None


def build_runtime_facade():
    from services.agent_runtime_composition import build_agent_session_runtime_facade

    return build_agent_session_runtime_facade()


def _published_request(app_model: App, end_user: EndUser) -> RuntimeRequest:
    if str(app_model.tenant_id) != str(end_user.tenant_id):
        from core.agent_sdk.application.session_runtime.errors import RuntimeTargetNotFound

        raise RuntimeTargetNotFound("web principal owner chain mismatch")
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=str(app_model.tenant_id),
            actor_type="end_user",
            actor_id=str(end_user.id),
            authenticated_app_id=str(app_model.id),
        ),
        role=RuntimeRole.PUBLISHED,
    )


def _translate_runtime_fault(call: Callable[[], Any]) -> Any:
    """Map shared-runtime faults to Web HTTP errors at the transport boundary.

    ``RuntimeTargetNotFound`` (unknown/unauthorized app, owner mismatch, or a config
    integrity fault) and ``AgentNotPublished`` (a real agent with no published
    snapshot) both collapse to the same ``404 Agent not found``: an end user must
    not be able to distinguish an unpublished app from a nonexistent one, or the
    published existence of an app_id would leak.
    """
    try:
        return call()
    except (RuntimeTargetNotFound, AgentNotPublished) as exc:
        raise NotFound("Agent not found") from exc
    except InstanceInitializing as exc:
        raise AppInstanceInitializingHTTPError() from exc
    except InstanceMaintenance as exc:
        raise AppInstanceMaintenanceHTTPError() from exc
    except InstanceUnavailable as exc:
        raise AppInstanceUnavailableHTTPError() from exc
    except UnsupportedAttachment as exc:
        raise UnsupportedAttachmentHTTPError() from exc
    except InteractionNotFound as exc:
        raise InteractionNotFoundHTTPError() from exc
    except InteractionAlreadyResolved as exc:
        raise InteractionAlreadyResolvedHTTPError() from exc
    except ApprovalAuthorityTransferred as exc:
        raise ApprovalAuthorityTransferredHTTPError() from exc
    except RuntimeControlRejected as exc:
        raise RuntimeControlRejectedHTTPError() from exc


@web_ns.route("/agent/sessions/<uuid:session_id>/messages/<uuid:message_uuid>/attachments/<int:block_index>/content")
class PublishedAttachmentContentApi(WebApiResource):
    def get(self, app_model: App, end_user: EndUser, session_id: UUID, message_uuid: UUID, block_index: int):
        download = request.args.get("download", "false").lower() == "true"
        attachment = _translate_runtime_fault(
            lambda: build_runtime_facade().get_attachment_content(
                _published_request(app_model, end_user),
                str(session_id),
                str(message_uuid),
                block_index,
                download=download,
            )
        )
        response = Response(attachment.content, mimetype=attachment.media_type)
        response.headers.update(attachment.headers(download=download))
        return response


@web_ns.route("/agent/attachments/uploads")
class PublishedAttachmentUploadApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser):
        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            from werkzeug.exceptions import BadRequest

            raise BadRequest("A single file is required")
        from services.agent_runtime_composition import upload_agent_attachment

        metadata = _translate_runtime_fault(
            lambda: upload_agent_attachment(
                _published_request(app_model, end_user),
                filename=uploaded.filename or "file",
                media_type=uploaded.mimetype or "application/octet-stream",
                content=_read_upload_with_limit(uploaded),
            )
        )
        return metadata, 201


@web_ns.route("/agent/sessions")
class PublishedSessionListApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser):
        summary = _translate_runtime_fault(
            lambda: build_runtime_facade().create_session(_published_request(app_model, end_user))
        )
        return summary.model_dump(mode="json"), 201

    def get(self, app_model: App, end_user: EndUser):
        sessions = _translate_runtime_fault(
            lambda: build_runtime_facade().list_sessions(_published_request(app_model, end_user))
        )
        return [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in sessions], 200


@web_ns.route("/agent/sessions/<uuid:session_id>")
class PublishedSessionDetailApi(WebApiResource):
    def get(self, app_model: App, end_user: EndUser, session_id: UUID):
        detail = _translate_runtime_fault(
            lambda: build_runtime_facade().get_session(_published_request(app_model, end_user), str(session_id))
        )
        return detail.model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<uuid:session_id>/messages")
class PublishedSessionMessagesApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedMessagePayload.model_validate(request.get_json() or {})
        runtime_input = RuntimeInput(
            client_message_id=payload.client_message_id,
            text=payload.text,
            attachments=[AttachmentRef.model_validate(item.model_dump()) for item in payload.attachments],
            upload_ids=payload.upload_ids,
            metadata=payload.metadata,
        )
        ack = _translate_runtime_fault(
            lambda: build_runtime_facade().send(
                _published_request(app_model, end_user),
                str(session_id),
                runtime_input,
            )
        )
        return ack.model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<uuid:session_id>/events")
class PublishedSessionEventsApi(WebApiResource):
    def get(self, app_model: App, end_user: EndUser, session_id: UUID):
        events = _translate_runtime_fault(
            lambda: build_runtime_facade().subscribe_events(_published_request(app_model, end_user), str(session_id))
        )

        def _stream() -> Iterator[str]:
            try:
                for item in events:
                    if item.kind == "heartbeat":
                        if item.data:
                            yield item.data
                        continue
                    if item.event is not None:
                        yield f"data: {json.dumps(encode_session_event(item.event), separators=(',', ':'))}\n\n"
            finally:
                events.close()

        response = Response(stream_with_context(_stream()), mimetype="text/event-stream")
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        return response


@web_ns.route("/agent/sessions/<uuid:session_id>/stop")
class PublishedSessionStopApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedStopPayload.model_validate(request.get_json() or {})
        ack = _translate_runtime_fault(
            lambda: build_runtime_facade().stop(
                _published_request(app_model, end_user),
                StopTarget(session_id=str(session_id), run_id=payload.run_id),
                client_message_id=payload.client_message_id,
            )
        )
        return ack.model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<uuid:session_id>/interactions/<request_id>/resolve")
class PublishedSessionResolveInteractionApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID, request_id: str):
        payload = PublishedResolveInteractionPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().resolve_interaction(
                _published_request(app_model, end_user),
                str(session_id),
                request_id,
                payload.model_dump(),
            )
        )
        return result, 200


@web_ns.route("/agent/sessions/<uuid:session_id>/runtime/permission-mode")
class PublishedSessionPermissionModeApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedSessionPermissionModePayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().set_permission_mode(
                _published_request(app_model, end_user),
                str(session_id),
                payload.mode,
                client_request_id=payload.client_request_id,
            )
        )
        return result, 200


@web_ns.route("/agent/sessions/<uuid:session_id>/runtime/model")
class PublishedSessionModelApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedModelPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().set_model(
                _published_request(app_model, end_user),
                str(session_id),
                payload.model,
                client_request_id=payload.client_request_id,
            )
        )
        return result, 200

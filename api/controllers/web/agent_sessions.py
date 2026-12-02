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
from pydantic import BaseModel, ConfigDict
from werkzeug.exceptions import NotFound

from controllers.common.agent_session_wire import (
    ATTACHMENT_UPLOAD_PARAMS,
    AgentMessageAckResponse,
    AgentMessagePayload,
    AgentSessionDetailResponse,
    AgentSessionListResponse,
    AttachmentContentQuery,
    AttachmentErrorResponse,
    AttachmentUploadResponse,
    SessionAcceptedResponse,
    SessionCreatedResponse,
    SessionResolveResponse,
    WebSessionStopResponse,
    agent_session_detail_to_wire,
    encode_session_event,
    message_text_exceeds_limit,
)
from controllers.common.errors import NoFileUploadedError, TooManyFilesError
from controllers.common.fields import BinaryFileResponse, EventStreamResponse
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from controllers.common.session_management_http import SessionManagementHTTPError
from controllers.web import web_ns
from controllers.web.error import (
    AppInstanceConfigFaultHTTPError,
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    ApprovalAuthorityTransferredHTTPError,
    AttachmentConflictHTTPError,
    AttachmentInvalidHTTPError,
    AttachmentLimitExceededHTTPError,
    AttachmentNotFoundHTTPError,
    AttachmentTooLargeHTTPError,
    AttachmentUnsupportedHTTPError,
    AttachmentUploadUnavailableHTTPError,
    EmptyMessageHTTPError,
    InteractionAlreadyResolvedHTTPError,
    InteractionNotFoundHTTPError,
    MessageTooLargeHTTPError,
    RuntimeControlRejectedHTTPError,
    UnsupportedAttachmentHTTPError,
    UploadNotFoundHTTPError,
    UploadNotReadyHTTPError,
)
from controllers.web.wraps import WebApiResource
from core.agent_sdk.application.attachments.errors import (
    AttachmentConflict,
    AttachmentInvalid,
    AttachmentIOError,
    AttachmentLimitExceeded,
    AttachmentNotFound,
    AttachmentStateUnavailable,
    AttachmentTooLarge,
    AttachmentUnsupported,
    AttachmentUploadNotFound,
    AttachmentUploadNotReady,
)
from core.agent_sdk.application.session_management.errors import SessionManagementError
from core.agent_sdk.application.session_runtime.contracts import (
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
    ApprovalAuthorityTransferred,
    InstanceConfigFault,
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
from core.db.session_factory import session_factory
from models import App, EndUser

_MAX_ATTACHMENT_UPLOAD_BYTES = 15 * 1024 * 1024


def _read_upload_with_limit(uploaded) -> bytes:
    content = uploaded.stream.read(_MAX_ATTACHMENT_UPLOAD_BYTES + 1)
    if len(content) > _MAX_ATTACHMENT_UPLOAD_BYTES:
        raise AttachmentTooLargeHTTPError()
    return content


class PublishedMessagePayload(AgentMessagePayload):
    pass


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


register_schema_models(
    web_ns,
    PublishedMessagePayload,
    PublishedStopPayload,
    PublishedResolveInteractionPayload,
    PublishedSessionPermissionModePayload,
    PublishedModelPayload,
    AttachmentContentQuery,
)
register_response_schema_models(
    web_ns,
    AttachmentUploadResponse,
    AgentMessageAckResponse,
    AttachmentErrorResponse,
    BinaryFileResponse,
    SessionCreatedResponse,
    AgentSessionListResponse,
    AgentSessionDetailResponse,
    WebSessionStopResponse,
    SessionAcceptedResponse,
    SessionResolveResponse,
    EventStreamResponse,
)


def build_runtime_facade():
    from services.agent_runtime_composition import build_agent_session_runtime_facade

    return build_agent_session_runtime_facade()


def build_session_service():
    from services.agent_session_management_composition import build_agent_session_service

    return build_agent_session_service()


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


def _maybe_write_login_run_binding_published(app_model: App, session_id: str) -> None:
    """Publish 发消息前把入站登录态写入运行绑定键(与 preview 链路对称)。

    仅当该 app 在 Published 配置里使用了带 ``x-login-exchange`` / ``x-login-forward``
    声明的工具且本次入站请求带 ``userToken`` 时,才写 ``run_binding:{tenant}:{session}``。
    失败只记日志、不阻断发消息 —— 与 preview 侧 `_maybe_write_login_run_binding`
    同一兜底语义。
    """
    try:
        from core.db.session_factory import session_factory
        from services.agent_runtime_resolver import resolve_published_agent
        from services.login_forward_entry_service import maybe_write_run_binding, resolve_entry_declarations

        tenant_id = str(app_model.tenant_id)
        with session_factory.create_session() as session:
            agent = resolve_published_agent(session=session, tenant_id=tenant_id, app_id=str(app_model.id))
            if agent is None:
                return
            declarations = resolve_entry_declarations(tenant_id, agent, RuntimeRole.PUBLISHED)
        maybe_write_run_binding(
            tenant_id=tenant_id,
            session_id=session_id,
            cookies=request.cookies.to_dict(),
            headers=request.headers,
            declarations=declarations,
        )
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "login-state-forward run-binding write skipped (non-fatal) app_id=%s session_id=%s",
            app_model.id,
            session_id,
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
    except InstanceConfigFault as exc:
        raise AppInstanceConfigFaultHTTPError() from exc
    except InstanceInitializing as exc:
        raise AppInstanceInitializingHTTPError() from exc
    except InstanceMaintenance as exc:
        raise AppInstanceMaintenanceHTTPError() from exc
    except InstanceUnavailable as exc:
        raise AppInstanceUnavailableHTTPError() from exc
    except UnsupportedAttachment as exc:
        raise UnsupportedAttachmentHTTPError() from exc
    except AttachmentInvalid as exc:
        raise AttachmentInvalidHTTPError() from exc
    except AttachmentTooLarge as exc:
        raise AttachmentTooLargeHTTPError() from exc
    except AttachmentNotFound as exc:
        raise AttachmentNotFoundHTTPError() from exc
    except AttachmentUnsupported as exc:
        raise AttachmentUnsupportedHTTPError() from exc
    except AttachmentLimitExceeded as exc:
        raise AttachmentLimitExceededHTTPError() from exc
    except AttachmentUploadNotFound as exc:
        raise UploadNotFoundHTTPError() from exc
    except AttachmentUploadNotReady as exc:
        raise UploadNotReadyHTTPError() from exc
    except AttachmentConflict as exc:
        raise AttachmentConflictHTTPError() from exc
    except (AttachmentIOError, AttachmentStateUnavailable) as exc:
        raise AttachmentUploadUnavailableHTTPError() from exc
    except InteractionNotFound as exc:
        raise InteractionNotFoundHTTPError() from exc
    except InteractionAlreadyResolved as exc:
        raise InteractionAlreadyResolvedHTTPError() from exc
    except ApprovalAuthorityTransferred as exc:
        raise ApprovalAuthorityTransferredHTTPError() from exc
    except RuntimeControlRejected as exc:
        raise RuntimeControlRejectedHTTPError() from exc
    except SessionManagementError as exc:
        raise SessionManagementHTTPError(exc) from exc


@web_ns.route("/agent/availability")
class PublishedRuntimeAvailabilityApi(WebApiResource):
    @web_ns.doc(description="Published Agent 运行态可用性；只返回 available/reason，不泄漏节点信息。")
    def get(self, app_model: App, end_user: EndUser):
        from services.agent_runtime_availability import get_app_runtime_availability

        with session_factory.create_session() as session:
            payload = get_app_runtime_availability(session, str(app_model.id))
        return payload, 200


@web_ns.route("/agent/sessions/<string:session_id>/messages/<uuid:message_uuid>/attachments/<int:block_index>/content")
class PublishedAttachmentContentApi(WebApiResource):
    @web_ns.doc(params=query_params_from_model(AttachmentContentQuery), produces=["application/octet-stream"])
    @web_ns.response(200, "Attachment content", web_ns.models[BinaryFileResponse.__name__])
    @web_ns.response(404, "Attachment not found", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(413, "Attachment content too large", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(415, "Attachment unsupported", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(422, "Attachment invalid", web_ns.models[AttachmentErrorResponse.__name__])
    def get(self, app_model: App, end_user: EndUser, session_id: str, message_uuid: UUID, block_index: int):
        query = AttachmentContentQuery.model_validate(request.args.to_dict(flat=True))
        download = query.download == "true"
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
    @web_ns.doc(consumes=["multipart/form-data"], params=ATTACHMENT_UPLOAD_PARAMS)
    @web_ns.response(201, "Attachment uploaded", web_ns.models[AttachmentUploadResponse.__name__])
    @web_ns.response(400, "Exactly one file is required", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(413, "Attachment too large", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(422, "Attachment invalid", web_ns.models[AttachmentErrorResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        uploaded_files = list(request.files.items(multi=True))
        if not uploaded_files or not uploaded_files[0][1].filename:
            raise NoFileUploadedError()
        if len(uploaded_files) != 1 or uploaded_files[0][0] != "file":
            raise TooManyFilesError()
        uploaded = uploaded_files[0][1]
        from services.agent_runtime_composition import upload_agent_attachment

        metadata = _translate_runtime_fault(
            lambda: upload_agent_attachment(
                _published_request(app_model, end_user),
                filename=uploaded.filename or "file",
                media_type=uploaded.mimetype or "application/octet-stream",
                content=_read_upload_with_limit(uploaded),
            )
        )
        return AttachmentUploadResponse.model_validate(metadata).model_dump(mode="json"), 201


@web_ns.route("/agent/sessions")
class PublishedSessionListApi(WebApiResource):
    @web_ns.response(201, "Published session created", web_ns.models[SessionCreatedResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        session_id = _translate_runtime_fault(
            lambda: build_session_service().create(_published_request(app_model, end_user))
        )
        return {"session_id": session_id}, 201

    @web_ns.response(200, "Published sessions listed", web_ns.models[AgentSessionListResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        sessions = _translate_runtime_fault(
            lambda: build_runtime_facade().list_sessions(_published_request(app_model, end_user))
        )
        return [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in sessions], 200


@web_ns.route("/agent/sessions/<string:session_id>")
class PublishedSessionDetailApi(WebApiResource):
    @web_ns.response(200, "Published session detail", web_ns.models[AgentSessionDetailResponse.__name__])
    def get(self, app_model: App, end_user: EndUser, session_id: str):
        detail = _translate_runtime_fault(
            lambda: build_session_service().get_detail(_published_request(app_model, end_user), str(session_id))
        )
        return agent_session_detail_to_wire(detail).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/messages")
class PublishedSessionMessagesApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedMessagePayload.__name__])
    @web_ns.response(200, "Message accepted", web_ns.models[AgentMessageAckResponse.__name__])
    @web_ns.response(404, "Attachment upload not found", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(409, "Attachment upload not ready", web_ns.models[AttachmentErrorResponse.__name__])
    @web_ns.response(422, "Invalid message attachment contract", web_ns.models[AttachmentErrorResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        payload = PublishedMessagePayload.model_validate(request.get_json() or {})
        if message_text_exceeds_limit(payload):
            raise MessageTooLargeHTTPError()
        if not payload.text.strip() and not payload.upload_ids:
            raise EmptyMessageHTTPError()
        _maybe_write_login_run_binding_published(app_model, str(session_id))
        runtime_input = RuntimeInput(
            client_message_id=str(payload.client_message_id),
            text=payload.text,
            session_key=(request.headers.get("X-Session-Key") or "").strip() or None,
            upload_ids=payload.upload_ids,
        )
        ack = _translate_runtime_fault(
            lambda: build_session_service().send(
                _published_request(app_model, end_user),
                str(session_id),
                runtime_input,
                group_id=payload.group_id,
                agent_id=None,
            )
        )
        return AgentMessageAckResponse(
            accepted=ack.accepted,
            session_id=ack.session_id,
            client_message_id=ack.client_message_id,
            run_id=ack.run_id,
        ).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/events")
class PublishedSessionEventsApi(WebApiResource):
    @web_ns.doc(produces=["text/event-stream"])
    @web_ns.response(200, "Published session event stream", web_ns.models[EventStreamResponse.__name__])
    def get(self, app_model: App, end_user: EndUser, session_id: str):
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


@web_ns.route("/agent/app-events")
class PublishedAppEventsApi(WebApiResource):
    @web_ns.doc(produces=["text/event-stream"])
    @web_ns.response(200, "Published app event stream", web_ns.models[EventStreamResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        events = _translate_runtime_fault(
            lambda: build_runtime_facade().subscribe_app_events(_published_request(app_model, end_user))
        )

        def _stream() -> Iterator[str]:
            try:
                yield from events
            finally:
                events.close()

        response = Response(stream_with_context(_stream()), mimetype="text/event-stream")
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        return response


@web_ns.route("/agent/sessions/<string:session_id>/stop")
class PublishedSessionStopApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedStopPayload.__name__])
    @web_ns.response(200, "Published run stop requested", web_ns.models[WebSessionStopResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        payload = PublishedStopPayload.model_validate(request.get_json() or {})
        ack = _translate_runtime_fault(
            lambda: build_runtime_facade().stop(
                _published_request(app_model, end_user),
                StopTarget(session_id=str(session_id), run_id=payload.run_id),
                client_message_id=payload.client_message_id,
            )
        )
        return ack.model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/interactions/<request_id>/resolve")
class PublishedSessionResolveInteractionApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedResolveInteractionPayload.__name__])
    @web_ns.response(200, "Interaction resolved", web_ns.models[SessionResolveResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str, request_id: str):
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


@web_ns.route("/agent/sessions/<string:session_id>/runtime/permission-mode")
class PublishedSessionPermissionModeApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedSessionPermissionModePayload.__name__])
    @web_ns.response(200, "Permission mode updated", web_ns.models[SessionAcceptedResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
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


@web_ns.route("/agent/sessions/<string:session_id>/runtime/model")
class PublishedSessionModelApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedModelPayload.__name__])
    @web_ns.response(200, "Session model updated", web_ns.models[SessionAcceptedResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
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

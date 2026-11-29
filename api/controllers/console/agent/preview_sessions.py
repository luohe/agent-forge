"""Console Preview transport adapter for the shared Agent Session Runtime."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any, Literal
from uuid import UUID

from flask import Response, request, stream_with_context
from flask_restx import Resource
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
    agent_session_detail_to_wire,
    encode_session_event,
    message_text_exceeds_limit,
)
from controllers.common.errors import NoFileUploadedError, TooManyFilesError
from controllers.common.fields import BinaryFileResponse, EventStreamResponse
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from controllers.common.session_management_http import SessionManagementHTTPError
from controllers.console import console_ns
from controllers.console.agent.error import (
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
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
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
from libs.login import login_required
from models import Account

_MAX_ATTACHMENT_UPLOAD_BYTES = 15 * 1024 * 1024


def _read_upload_with_limit(uploaded) -> bytes:
    content = uploaded.stream.read(_MAX_ATTACHMENT_UPLOAD_BYTES + 1)
    if len(content) > _MAX_ATTACHMENT_UPLOAD_BYTES:
        raise AttachmentTooLargeHTTPError()
    return content


class PreviewMessagePayload(AgentMessagePayload):
    pass


class PreviewStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str


class PreviewResolveInteractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str
    behavior: str
    updated_input: dict | None = None
    permission_mode: Literal["default", "acceptEdits"] | None = None
    message: str = ""
    interrupt: bool = False


class PreviewSessionPermissionModePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    mode: SessionPermissionMode


class PreviewModelPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_request_id: str
    model: str | None = None


register_schema_models(
    console_ns,
    PreviewMessagePayload,
    PreviewStopPayload,
    PreviewResolveInteractionPayload,
    PreviewSessionPermissionModePayload,
    PreviewModelPayload,
    AttachmentContentQuery,
)
register_response_schema_models(
    console_ns,
    AttachmentUploadResponse,
    AgentMessageAckResponse,
    AttachmentErrorResponse,
    BinaryFileResponse,
    SessionCreatedResponse,
    AgentSessionListResponse,
    AgentSessionDetailResponse,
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


def _runtime_request(current_user: Account, agent_id: UUID) -> RuntimeRequest:
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=current_user.current_tenant_id,
            actor_type="account",
            actor_id=str(current_user.id),
        ),
        role=RuntimeRole.PREVIEW,
        requested_agent_id=str(agent_id),
    )


def _maybe_write_login_run_binding(current_user: Account, agent_id: UUID, session_id: str) -> None:
    """登录态转发出站阶段 3：发消息前把入站凭证写入运行绑定键（如适用）。

    仅当该 app 使用了带 ``x-login-exchange``/``x-login-forward`` 的工具且本次入站
    请求携带 ``userToken`` 时写入；否则零改动。失败只记日志、不阻断发消息。
    """
    try:
        from core.db.session_factory import session_factory
        from services.agent_runtime_resolver import resolve_preview_agent_app
        from services.login_forward_entry_service import maybe_write_run_binding, resolve_entry_declarations

        tenant_id = current_user.current_tenant_id
        if not tenant_id:
            return
        with session_factory.create_session() as session:
            resolved = resolve_preview_agent_app(session=session, tenant_id=tenant_id, agent_id=str(agent_id))
            if resolved is None:
                return
            agent = resolved[0]
            declarations = resolve_entry_declarations(tenant_id, agent, RuntimeRole.PREVIEW)
        maybe_write_run_binding(
            tenant_id=tenant_id,
            session_id=session_id,
            cookies=request.cookies.to_dict(),
            headers=request.headers,
            declarations=declarations,
        )
    except Exception:
        logging.getLogger(__name__).exception("login-state-forward run-binding write skipped (non-fatal)")


def _validate_message(payload: PreviewMessagePayload) -> None:
    if message_text_exceeds_limit(payload):
        raise MessageTooLargeHTTPError()
    if not payload.text.strip() and not payload.upload_ids:
        raise EmptyMessageHTTPError()


def _runtime_input(payload: PreviewMessagePayload) -> RuntimeInput:
    return RuntimeInput(
        client_message_id=str(payload.client_message_id),
        text=payload.text,
        session_key=(request.headers.get("X-Session-Key") or "").strip() or None,
        upload_ids=payload.upload_ids,
    )


def _translate_runtime_fault(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except RuntimeTargetNotFound as exc:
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


def _sse_response(stream: Callable[[], Iterator[str]]) -> Response:
    response = Response(stream_with_context(stream()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions")
class PreviewSessionListApi(Resource):
    @console_ns.response(201, "Preview session created", console_ns.models[SessionCreatedResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        session_id = _translate_runtime_fault(
            lambda: build_session_service().create(_runtime_request(current_user, agent_id))
        )
        return {"session_id": session_id}, 201

    @console_ns.response(200, "Preview sessions listed", console_ns.models[AgentSessionListResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        sessions = _translate_runtime_fault(
            lambda: build_runtime_facade().list_sessions(_runtime_request(current_user, agent_id))
        )
        return [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in sessions], 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/messages")
class PreviewSessionMessagesApi(Resource):
    @console_ns.expect(console_ns.models[PreviewMessagePayload.__name__])
    @console_ns.response(200, "Message accepted", console_ns.models[AgentMessageAckResponse.__name__])
    @console_ns.response(404, "Attachment upload not found", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(409, "Attachment upload not ready", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(
        422, "Invalid message attachment contract", console_ns.models[AttachmentErrorResponse.__name__]
    )
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewMessagePayload.model_validate(request.get_json() or {})
        _validate_message(payload)
        _maybe_write_login_run_binding(current_user, agent_id, str(session_id))
        result = _translate_runtime_fault(
            lambda: build_session_service().send(
                _runtime_request(current_user, agent_id),
                str(session_id),
                _runtime_input(payload),
                group_id=payload.group_id,
                agent_id=str(agent_id),
            )
        )
        return AgentMessageAckResponse(
            accepted=result.accepted,
            session_id=result.session_id,
            client_message_id=result.client_message_id,
            run_id=result.run_id,
        ).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/events")
class PreviewSessionEventsApi(Resource):
    @console_ns.doc(produces=["text/event-stream"])
    @console_ns.response(200, "Preview session event stream", console_ns.models[EventStreamResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: str):
        runtime_request = _runtime_request(current_user, agent_id)
        facade = build_runtime_facade()

        subscription = _translate_runtime_fault(lambda: facade.subscribe_events(runtime_request, str(session_id)))

        def _stream() -> Iterator[str]:
            try:
                for item in subscription:
                    if item.kind == "heartbeat":
                        if item.data:
                            yield item.data
                        continue
                    if item.event is not None:
                        yield f"data: {json.dumps(encode_session_event(item.event), separators=(',', ':'))}\n\n"
            finally:
                subscription.close()

        return _sse_response(_stream)


@console_ns.route("/agent/<uuid:agent_id>/preview/app-events")
class PreviewAppEventsApi(Resource):
    @console_ns.doc(produces=["text/event-stream"])
    @console_ns.response(200, "Preview app event stream", console_ns.models[EventStreamResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        runtime_request = _runtime_request(current_user, agent_id)
        facade = build_runtime_facade()

        subscription = _translate_runtime_fault(lambda: facade.subscribe_app_events(runtime_request))

        def _stream() -> Iterator[str]:
            try:
                yield from subscription
            finally:
                subscription.close()

        return _sse_response(_stream)


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/stop")
class PreviewSessionStopApi(Resource):
    @console_ns.expect(console_ns.models[PreviewStopPayload.__name__])
    @console_ns.response(200, "Preview run stop requested", console_ns.models[SessionAcceptedResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewStopPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().stop(
                _runtime_request(current_user, agent_id),
                StopTarget(session_id=str(session_id)),
                client_message_id=payload.client_message_id,
            )
        )
        return {"accepted": result.accepted}, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/interactions/<request_id>/resolve")
class PreviewSessionResolveInteractionApi(Resource):
    @console_ns.expect(console_ns.models[PreviewResolveInteractionPayload.__name__])
    @console_ns.response(200, "Interaction resolved", console_ns.models[SessionResolveResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str, request_id: str):
        payload = PreviewResolveInteractionPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().resolve_interaction(
                _runtime_request(current_user, agent_id),
                str(session_id),
                request_id,
                payload.model_dump(),
            )
        )
        return result, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/runtime/permission-mode")
class PreviewSessionPermissionModeApi(Resource):
    @console_ns.expect(console_ns.models[PreviewSessionPermissionModePayload.__name__])
    @console_ns.response(200, "Permission mode updated", console_ns.models[SessionAcceptedResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewSessionPermissionModePayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().set_permission_mode(
                _runtime_request(current_user, agent_id),
                str(session_id),
                payload.mode,
                client_request_id=payload.client_request_id,
            )
        )
        return result, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/runtime/model")
class PreviewSessionModelApi(Resource):
    @console_ns.expect(console_ns.models[PreviewModelPayload.__name__])
    @console_ns.response(200, "Session model updated", console_ns.models[SessionAcceptedResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewModelPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().set_model(
                _runtime_request(current_user, agent_id),
                str(session_id),
                payload.model,
                client_request_id=payload.client_request_id,
            )
        )
        return result, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>")
class PreviewSessionDetailApi(Resource):
    @console_ns.response(200, "Preview session detail", console_ns.models[AgentSessionDetailResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: str):
        detail = _translate_runtime_fault(
            lambda: build_session_service().get_detail(
                _runtime_request(current_user, agent_id),
                str(session_id),
            )
        )
        return agent_session_detail_to_wire(detail).model_dump(mode="json"), 200


@console_ns.route(
    "/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/messages/<uuid:message_uuid>/attachments/<int:block_index>/content"
)
class PreviewAttachmentContentApi(Resource):
    @console_ns.doc(
        params=query_params_from_model(AttachmentContentQuery),
        produces=["application/octet-stream"],
    )
    @console_ns.response(200, "Attachment content", console_ns.models[BinaryFileResponse.__name__])
    @console_ns.response(404, "Attachment not found", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(413, "Attachment content too large", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(415, "Attachment unsupported", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(422, "Attachment invalid", console_ns.models[AttachmentErrorResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: str, message_uuid: UUID, block_index: int):
        query = AttachmentContentQuery.model_validate(request.args.to_dict(flat=True))
        download = query.download == "true"
        attachment = _translate_runtime_fault(
            lambda: build_runtime_facade().get_attachment_content(
                _runtime_request(current_user, agent_id),
                str(session_id),
                str(message_uuid),
                block_index,
                download=download,
            )
        )
        response = Response(attachment.content, mimetype=attachment.media_type)
        response.headers.update(attachment.headers(download=download))
        return response


@console_ns.route("/agent/<uuid:agent_id>/preview/attachments/uploads")
class PreviewAttachmentUploadApi(Resource):
    @console_ns.doc(consumes=["multipart/form-data"], params=ATTACHMENT_UPLOAD_PARAMS)
    @console_ns.response(201, "Attachment uploaded", console_ns.models[AttachmentUploadResponse.__name__])
    @console_ns.response(400, "Exactly one file is required", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(413, "Attachment too large", console_ns.models[AttachmentErrorResponse.__name__])
    @console_ns.response(422, "Attachment invalid", console_ns.models[AttachmentErrorResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        uploaded_files = list(request.files.items(multi=True))
        if not uploaded_files or not uploaded_files[0][1].filename:
            raise NoFileUploadedError()
        if len(uploaded_files) != 1 or uploaded_files[0][0] != "file":
            raise TooManyFilesError()
        uploaded = uploaded_files[0][1]
        from services.agent_runtime_composition import upload_agent_attachment

        metadata = _translate_runtime_fault(
            lambda: upload_agent_attachment(
                _runtime_request(current_user, agent_id),
                filename=uploaded.filename or "file",
                media_type=uploaded.mimetype or "application/octet-stream",
                content=_read_upload_with_limit(uploaded),
            )
        )
        return AttachmentUploadResponse.model_validate(metadata).model_dump(mode="json"), 201


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/files")
class PreviewSessionFilesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        """Upload remains on the existing Preview path until attachment materialization."""
        from controllers.console.agent.preview_session_files import upload_preview_file

        return upload_preview_file(current_user=current_user, agent_id=agent_id)

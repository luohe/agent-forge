"""Console Preview transport adapter for the shared Agent Session Runtime."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Literal
from uuid import UUID

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import NotFound

from controllers.common.agent_session_wire import encode_session_event
from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    ApprovalAuthorityTransferredHTTPError,
    EmptyMessageHTTPError,
    InteractionAlreadyResolvedHTTPError,
    InteractionNotFoundHTTPError,
    MessageTooLargeHTTPError,
    RuntimeControlRejectedHTTPError,
    UnsupportedAttachmentHTTPError,
)
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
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
from libs.login import login_required
from models import Account

_MAX_TEXT_BYTES = 65536
_MAX_ATTACHMENT_UPLOAD_BYTES = 15 * 1024 * 1024


def _read_upload_with_limit(uploaded) -> bytes:
    content = uploaded.stream.read(_MAX_ATTACHMENT_UPLOAD_BYTES + 1)
    if len(content) > _MAX_ATTACHMENT_UPLOAD_BYTES:
        raise MessageTooLargeHTTPError()
    return content


class PreviewFileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    name: str


class PreviewMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    text: str = ""
    files: list[PreviewFileRef] = Field(default_factory=list)
    upload_ids: list[str] = Field(default_factory=list)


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


def build_runtime_facade():
    from services.agent_runtime_composition import build_agent_session_runtime_facade

    return build_agent_session_runtime_facade()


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


def _validate_message(payload: PreviewMessagePayload) -> None:
    if len(payload.text.encode("utf-8")) > _MAX_TEXT_BYTES:
        raise MessageTooLargeHTTPError()
    if not payload.text.strip() and not payload.files and not payload.upload_ids:
        raise EmptyMessageHTTPError()


def _runtime_input(payload: PreviewMessagePayload) -> RuntimeInput:
    return RuntimeInput(
        client_message_id=payload.client_message_id,
        text=payload.text,
        attachments=[
            AttachmentRef(kind="workspace_file", reference=file.path, name=file.name) for file in payload.files
        ],
        upload_ids=payload.upload_ids,
    )


def _translate_runtime_fault(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except RuntimeTargetNotFound as exc:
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


def _sse_response(stream: Callable[[], Iterator[str]]) -> Response:
    response = Response(stream_with_context(stream()), mimetype="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions")
class PreviewSessionListApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        summary = _translate_runtime_fault(
            lambda: build_runtime_facade().create_session(_runtime_request(current_user, agent_id))
        )
        return {"session_id": summary.session_id}, 201

    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        sessions = _translate_runtime_fault(
            lambda: build_runtime_facade().list_sessions(_runtime_request(current_user, agent_id))
        )
        return [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in sessions], 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/messages")
class PreviewSessionMessagesApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
        payload = PreviewMessagePayload.model_validate(request.get_json() or {})
        _validate_message(payload)
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().send(
                _runtime_request(current_user, agent_id),
                str(session_id),
                _runtime_input(payload),
            )
        )
        return {"accepted": result.accepted}, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/events")
class PreviewSessionEventsApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: UUID):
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


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/stop")
class PreviewSessionStopApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
        payload = PreviewStopPayload.model_validate(request.get_json() or {})
        result = _translate_runtime_fault(
            lambda: build_runtime_facade().stop(
                _runtime_request(current_user, agent_id),
                StopTarget(session_id=str(session_id)),
                client_message_id=payload.client_message_id,
            )
        )
        return {"accepted": result.accepted}, 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/interactions/<request_id>/resolve")
class PreviewSessionResolveInteractionApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID, request_id: str):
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


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/runtime/permission-mode")
class PreviewSessionPermissionModeApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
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


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/runtime/model")
class PreviewSessionModelApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: UUID):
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


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>")
class PreviewSessionDetailApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: UUID):
        detail = _translate_runtime_fault(
            lambda: build_runtime_facade().get_session(
                _runtime_request(current_user, agent_id),
                str(session_id),
            )
        )
        return {
            "session_id": detail.session_id,
            "instance_status": detail.instance_status,
            "messages": detail.messages,
        }, 200


@console_ns.route(
    "/agent/<uuid:agent_id>/preview/sessions/<uuid:session_id>/messages/<uuid:message_uuid>/attachments/<int:block_index>/content"
)
class PreviewAttachmentContentApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID, session_id: UUID, message_uuid: UUID, block_index: int):
        attachment = _translate_runtime_fault(
            lambda: build_runtime_facade().get_attachment_content(
                _runtime_request(current_user, agent_id),
                str(session_id),
                str(message_uuid),
                block_index,
                download=request.args.get("download", "false").lower() == "true",
            )
        )
        response = Response(attachment.content, mimetype=attachment.media_type)
        response.headers.update(attachment.headers(download=request.args.get("download", "false").lower() == "true"))
        return response


@console_ns.route("/agent/<uuid:agent_id>/preview/attachments/uploads")
class PreviewAttachmentUploadApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            raise EmptyMessageHTTPError()
        from services.agent_runtime_composition import upload_agent_attachment

        metadata = _translate_runtime_fault(
            lambda: upload_agent_attachment(
                _runtime_request(current_user, agent_id),
                filename=uploaded.filename or "file",
                media_type=uploaded.mimetype or "application/octet-stream",
                content=_read_upload_with_limit(uploaded),
            )
        )
        return metadata, 201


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

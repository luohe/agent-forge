"""Console Preview transport adapter for the shared Agent Session Runtime."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field
from werkzeug.exceptions import NotFound

from controllers.console import console_ns
from controllers.console.agent.error import (
    AppInstanceInitializingHTTPError,
    AppInstanceMaintenanceHTTPError,
    AppInstanceUnavailableHTTPError,
    EmptyMessageHTTPError,
    MessageTooLargeHTTPError,
    UnsupportedAttachmentHTTPError,
)
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    RuntimeEvent,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from core.agent_sdk.application.session_runtime.errors import (
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    RuntimeTargetNotFound,
    UnsupportedAttachment,
)
from libs.login import login_required
from models import Account

_MAX_TEXT_BYTES = 65536


class PreviewFileRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    name: str


class PreviewMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    text: str = ""
    files: list[PreviewFileRef] = Field(default_factory=list)


class PreviewStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str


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
    if not payload.text.strip() and not payload.files:
        raise EmptyMessageHTTPError()


def _runtime_input(payload: PreviewMessagePayload) -> RuntimeInput:
    return RuntimeInput(
        client_message_id=payload.client_message_id,
        text=payload.text,
        attachments=[
            AttachmentRef(kind="workspace_file", reference=file.path, name=file.name) for file in payload.files
        ],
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


def _preview_wire_event(event: RuntimeEvent) -> dict[str, Any]:
    event_name = {
        "accepted": "message_accepted",
        "text": "message",
        "tool": "agent_thought",
        "terminal": "error" if event.payload.get("code") != "completed" else "message_end",
        "system": "system",
        "interaction_required": "system",
    }[event.type]
    wire = dict(event.payload)
    wire.update(
        {
            "event": event_name,
            "session_id": event.session_id,
            "sdk_session_id": event.sdk_session_id,
            "run_id": event.run_id,
            "sequence": event.sequence,
            "sdk_uuid": event.event_id,
        }
    )
    return wire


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
                        yield f"data: {json.dumps(_preview_wire_event(item.event), separators=(',', ':'))}\n\n"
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

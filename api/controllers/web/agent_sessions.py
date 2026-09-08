"""Unregistered Published Web transport contract for the shared Session Runtime.

Phase 1 deliberately does not import this module from ``controllers.web`` and does
not attach routes. It freezes the production-shaped App/EndUser → Published
Runtime request mapping while the publish and durable ownership data layers remain
unavailable and fail closed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from uuid import UUID

from flask import Response, request, stream_with_context
from pydantic import BaseModel, ConfigDict, Field

from controllers.web.wraps import WebApiResource
from core.agent_sdk.application.session_runtime.contracts import (
    AttachmentRef,
    RuntimeEvent,
    RuntimeInput,
    RuntimePrincipal,
    RuntimeRequest,
    RuntimeRole,
    StopTarget,
)
from models import App, EndUser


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
    metadata: dict = Field(default_factory=dict)


class PublishedStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_message_id: str
    run_id: str | None = None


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


class PublishedSessionListApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser):
        summary = build_runtime_facade().create_session(_published_request(app_model, end_user))
        return summary.model_dump(mode="json"), 201

    def get(self, app_model: App, end_user: EndUser):
        sessions = build_runtime_facade().list_sessions(_published_request(app_model, end_user))
        return [item.model_dump(mode="json") if isinstance(item, BaseModel) else item for item in sessions], 200


class PublishedSessionDetailApi(WebApiResource):
    def get(self, app_model: App, end_user: EndUser, session_id: UUID):
        detail = build_runtime_facade().get_session(_published_request(app_model, end_user), str(session_id))
        return detail.model_dump(mode="json"), 200


class PublishedSessionMessagesApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedMessagePayload.model_validate(request.get_json() or {})
        runtime_input = RuntimeInput(
            client_message_id=payload.client_message_id,
            text=payload.text,
            attachments=[AttachmentRef.model_validate(item.model_dump()) for item in payload.attachments],
            metadata=payload.metadata,
        )
        ack = build_runtime_facade().send(
            _published_request(app_model, end_user),
            str(session_id),
            runtime_input,
        )
        return ack.model_dump(mode="json"), 200


class PublishedSessionEventsApi(WebApiResource):
    def get(self, app_model: App, end_user: EndUser, session_id: UUID):
        events = build_runtime_facade().subscribe_events(_published_request(app_model, end_user), str(session_id))

        def _stream() -> Iterator[str]:
            try:
                for item in events:
                    if item.kind == "heartbeat":
                        if item.data:
                            yield item.data
                        continue
                    if item.event is not None:
                        yield f"data: {json.dumps(_published_event(item.event), separators=(',', ':'))}\n\n"
            finally:
                events.close()

        response = Response(stream_with_context(_stream()), mimetype="text/event-stream")
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        return response


class PublishedSessionStopApi(WebApiResource):
    def post(self, app_model: App, end_user: EndUser, session_id: UUID):
        payload = PublishedStopPayload.model_validate(request.get_json() or {})
        ack = build_runtime_facade().stop(
            _published_request(app_model, end_user),
            StopTarget(session_id=str(session_id), run_id=payload.run_id),
            client_message_id=payload.client_message_id,
        )
        return ack.model_dump(mode="json"), 200


def _published_event(event: RuntimeEvent) -> dict:
    return {
        "event": event.type,
        "session_id": event.session_id,
        "run_id": event.run_id,
        "sequence": event.sequence,
        "event_id": event.event_id,
        "payload": event.payload,
    }

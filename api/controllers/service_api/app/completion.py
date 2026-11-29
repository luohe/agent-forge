from collections.abc import Callable
from typing import Any, Literal
from uuid import UUID, uuid4

from flask import Response, request, stream_with_context
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field

from configs import dify_config
from controllers.common.schema import register_schema_models
from controllers.service_api import service_api_ns
from controllers.service_api.app.error import (
    AgentNotFoundError,
    AgentRunError,
    AppInstanceConfigFaultError,
    AppInstanceInitializingError,
    AppInstanceMaintenanceError,
    AppInstanceUnavailableError,
    ApprovalAuthorityTransferredError,
    InteractionAlreadyResolvedError,
    InteractionNotFoundError,
    NotChatAppError,
    PermissionDeniedError,
    RunNotActiveError,
    RunTimeoutError,
    SessionBusyError,
)
from controllers.service_api.wraps import FetchUserArg, WhereisUserArg, validate_app_token
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRequest, RuntimeRole
from core.agent_sdk.application.session_runtime.errors import (
    AgentNotPublished,
    ApprovalAuthorityTransferred,
    InstanceConfigFault,
    InstanceInitializing,
    InstanceMaintenance,
    InstanceUnavailable,
    InteractionAlreadyResolved,
    InteractionNotFound,
    RunNotActive,
    RuntimeTargetNotFound,
    SessionBusy,
)
from models.model import App, AppMode, EndUser
from services.agent_service_api_service import AgentServiceApiService, AgentServiceRunError, AgentServiceRunTimeoutError
from services.app_invocation_guardrail import AppInvocationGuardrail


def build_agent_service() -> AgentServiceApiService:
    from services.agent_runtime_composition import build_agent_session_runtime_facade

    return AgentServiceApiService(facade=build_agent_session_runtime_facade())


def _service_runtime_request(app_model: App, end_user: EndUser) -> RuntimeRequest:
    if str(app_model.tenant_id) != str(end_user.tenant_id):
        raise RuntimeTargetNotFound("service principal owner chain mismatch")
    return RuntimeRequest(
        principal=RuntimePrincipal(
            tenant_id=str(app_model.tenant_id),
            actor_type="service_end_user",
            actor_id=str(end_user.id),
            authenticated_app_id=str(app_model.id),
        ),
        role=RuntimeRole.PUBLISHED,
    )


def _translate_agent_runtime_fault(call: Callable[[], Any]) -> Any:
    try:
        return call()
    except (RuntimeTargetNotFound, AgentNotPublished) as exc:
        raise AgentNotFoundError() from exc
    except InstanceConfigFault as exc:
        raise AppInstanceConfigFaultError() from exc
    except InstanceInitializing as exc:
        raise AppInstanceInitializingError() from exc
    except InstanceMaintenance as exc:
        raise AppInstanceMaintenanceError() from exc
    except InstanceUnavailable as exc:
        raise AppInstanceUnavailableError() from exc
    except SessionBusy as exc:
        raise SessionBusyError() from exc
    except RunNotActive as exc:
        raise RunNotActiveError() from exc
    except InteractionNotFound as exc:
        raise InteractionNotFoundError() from exc
    except InteractionAlreadyResolved as exc:
        raise InteractionAlreadyResolvedError() from exc
    except ApprovalAuthorityTransferred as exc:
        raise ApprovalAuthorityTransferredError() from exc
    except AgentServiceRunTimeoutError as exc:
        raise RunTimeoutError() from exc
    except AgentServiceRunError as exc:
        if exc.code == "permission_denied":
            raise PermissionDeniedError(str(exc)) from exc
        error = AgentRunError(str(exc))
        error.error_code = exc.code
        error.code = exc.status
        if error.data is not None:
            error.data.update(code=exc.code, status=exc.status, message=str(exc))
        raise error from exc


class AgentChatRequestPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inputs: dict[str, Any] = Field(default_factory=dict)
    query: str
    user: str
    session_id: UUID | None = None
    response_mode: Literal["blocking", "streaming"] = "streaming"


class AgentStopPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: str
    client_message_id: str | None = None


class AgentResolveInteractionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: str
    kind: Literal["tool_permission", "ask_question", "exit_plan"]
    behavior: Literal["allow", "deny"]
    updated_input: dict[str, Any] | None = None
    permission_mode: Literal["default", "acceptEdits"] | None = None
    message: str = ""
    interrupt: bool = False


register_schema_models(service_api_ns, AgentChatRequestPayload)


@service_api_ns.route("/chat-messages")
class ChatApi(Resource):
    @service_api_ns.doc("create_chat_message")
    @service_api_ns.doc(description="Send a message to an Agent application")
    @service_api_ns.doc(
        responses={
            200: "Message sent successfully",
            400: "Bad request - invalid parameters",
            401: "Unauthorized - invalid API token",
            404: "Agent app not found or not published",
            429: "Too many concurrent requests",
            500: "Internal server error",
        }
    )
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.JSON, required=True))
    def post(self, app_model: App, end_user: EndUser):
        """Send a message to an Agent application.

        Only Agent app mode is served here; legacy chatbot / completion / workflow
        modes were removed. Streaming (SSE) is the default; `blocking` waits for
        the final result.
        """
        app_mode = AppMode.value_of(app_model.mode)
        if app_mode != AppMode.AGENT:
            raise NotChatAppError()

        payload = AgentChatRequestPayload.model_validate(service_api_ns.payload or {})
        runtime_request = _service_runtime_request(app_model, end_user)
        service = build_agent_service()
        session_id = (
            str(payload.session_id)
            if payload.session_id
            else str(_translate_agent_runtime_fault(lambda: service.create_session(runtime_request)))
        )
        lease = AppInvocationGuardrail.acquire(app_model)
        session_key = (request.headers.get("X-Session-Key") or "").strip() or None
        if payload.response_mode == "streaming":
            try:
                stream = _translate_agent_runtime_fault(
                    lambda: service.run_streaming(
                        runtime_request,
                        session_id,
                        payload.query,
                        lease=lease,
                        session_key=session_key,
                    )
                )
            except Exception:
                lease.release()
                raise
            response = Response(stream_with_context(stream), mimetype="text/event-stream")
            response.headers["Cache-Control"] = "no-cache"
            response.headers["X-Accel-Buffering"] = "no"
            return response
        return _translate_agent_runtime_fault(
            lambda: service.run_blocking(
                runtime_request,
                session_id,
                payload.query,
                timeout=float(dify_config.APP_MAX_EXECUTION_TIME),
                lease=lease,
                session_key=session_key,
            )
        )


@service_api_ns.route("/chat-messages/<string:session_id>/runs/<string:run_id>/stop")
class AgentChatRunStopApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.JSON, required=True))
    def post(self, app_model: App, end_user: EndUser, session_id: str, run_id: str):
        if AppMode.value_of(app_model.mode) != AppMode.AGENT:
            raise NotChatAppError()
        payload = AgentStopPayload.model_validate(request.get_json() or {})
        ack = _translate_agent_runtime_fault(
            lambda: build_agent_service().stop_run(
                _service_runtime_request(app_model, end_user),
                str(session_id),
                run_id,
                client_message_id=payload.client_message_id or str(uuid4()),
            )
        )
        return ack.model_dump(mode="json"), 200


@service_api_ns.route(
    "/chat-messages/<string:session_id>/runs/<string:run_id>/interactions/<string:request_id>/resolve"
)
class AgentChatInteractionResolveApi(Resource):
    @validate_app_token(fetch_user_arg=FetchUserArg(fetch_from=WhereisUserArg.JSON, required=True))
    def post(self, app_model: App, end_user: EndUser, session_id: str, run_id: str, request_id: str):
        if AppMode.value_of(app_model.mode) != AppMode.AGENT:
            raise NotChatAppError()
        payload = AgentResolveInteractionPayload.model_validate(request.get_json() or {})
        decision = payload.model_dump(exclude={"user"})
        decision["run_id"] = run_id
        result = _translate_agent_runtime_fault(
            lambda: build_agent_service().resolve_interaction(
                _service_runtime_request(app_model, end_user), str(session_id), request_id, decision
            )
        )
        return result, 200

"""Console HTTP surface for the Agent Roster and Composer (P0).

These endpoints are keyed by ``agent_id`` only. The tenant owner chain is
resolved server-side from ``current_user.current_tenant_id``; clients never
supply ``tenant_id``, ``app_id``, or ``config_snapshot_id``. The controllers
stay thin: parse input, call the roster service, serialize or translate errors.
"""

from __future__ import annotations

import logging
from typing import Any, Literal
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session
from werkzeug.exceptions import NotFound

from configs import dify_config
from controllers.common.errors import InvalidArgumentError
from controllers.common.schema import (
    query_params_from_model,
    register_response_schema_models,
    register_schema_models,
)
from controllers.console import console_ns
from controllers.console.agent.error import (
    AgentConfigNotReadyHTTPError,
    AgentNameConflictHTTPError,
    AgentNodeRequiredHTTPError,
    ModelCredentialUnavailableHTTPError,
    UnsupportedRuntimeConfigHTTPError,
)
from controllers.console.app.app import AppDetailSiteResponse
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    cloud_edition_billing_resource_check,
    edit_permission_required,
    rbac_permission_required,
    setup_required,
    with_current_user,
)
from core.db.session_factory import session_factory
from core.rbac import RBACResourceWhitelistScope
from fields.base import ResponseModel
from libs.helper import build_icon_url, dump_response, to_timestamp
from libs.login import login_required
from models import Account, App
from models.agent_app_instance import AgentAppNodeBinding, Node
from models.agent_config_entities import AgentSoulConfig
from services.agent_roster_service import (
    AgentConfigNotReadyError,
    AgentNameConflictError,
    ModelCredentialUnavailableError,
    RosterAgentNotFoundError,
    UnsupportedRuntimeConfigError,
    get_composer,
    get_roster_agent,
    get_roster_agent_by_app_id,
    list_roster_agents,
    publish_agent,
    resolve_runtime_app,
    save_composer,
    update_agent,
)
from services.app_service import AppService, CreateAppParams
from services.enterprise import rbac_service as enterprise_rbac_service
from tasks.create_agent_app_instance_task import queue_agent_app_instance_refresh
from tasks.initialize_created_app_rbac_access_task import initialize_created_app_rbac_access_task

logger = logging.getLogger(__name__)


def _queue_runtime_refresh(app_id: str, runtime_role: str) -> None:
    """Enqueue a rebuild after the draft or publish has already committed.

    A broker failure must not turn that committed write into an HTTP 500.
    """
    try:
        queue_agent_app_instance_refresh(app_id, runtime_role)
    except Exception:
        logger.exception("agent app rebuild enqueue failed after commit for %s/%s", app_id, runtime_role)


class RosterAgentListQuery(BaseModel):
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Page size (1-100)")
    sort_by: Literal["last_modified", "recently_created", "earliest_created"] = Field(
        default="last_modified",
        description=(
            "last_modified orders by updated_at descending; recently_created and earliest_created order by created_at"
        ),
    )
    name: str | None = Field(default=None, description="Filter by agent name substring")
    is_created_by_me: bool = Field(default=False, description="Only agents created by the current account")


class AgentAppCreatePayload(BaseModel):
    name: str = Field(..., min_length=1, description="Agent name")
    description: str | None = Field(default=None, description="Agent description (max 400 chars)", max_length=400)
    role: str | None = Field(default=None, description="Agent role", max_length=255)
    icon_type: str | None = Field(default=None, description="Icon type")
    icon: str | None = Field(default=None, description="Icon")
    icon_background: str | None = Field(default=None, description="Icon background color")
    # agent-node-placement FR-1: the node this Agent App binds to at creation.
    node_id: str | None = Field(default=None, description="Selected Agent node id", max_length=255)


class AgentUpdatePayload(BaseModel):
    # Name/description/role are the editable identity fields. The runtime node is
    # deliberately absent: it is a deployment-time placement decision, not a
    # rename, and is read-only on the detail page (see the `node` response field).
    name: str = Field(..., min_length=1, max_length=255, description="Agent name")
    description: str | None = Field(default=None, description="Agent description (max 400 chars)", max_length=400)
    role: str | None = Field(default=None, description="Agent role", max_length=255)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class ComposerSavePayload(BaseModel):
    # Keep the generated request contract compact; save_composer validates the
    # complete AgentSoulConfig and translates structural failures to business 422.
    agent_soul: dict[str, Any] = Field(..., description="Agent Soul configuration to persist")
    variant: Literal["agent_app"] = Field(default="agent_app", description="Composer variant")


class AgentNodeInfoResponse(ResponseModel):
    # Read-only view of the runtime node the Agent App is bound to. The edit flow
    # shows it locked (name/description/role edit, node placement read-only).
    node_id: str
    display_name: str | None = None


class RosterAgentResponse(ResponseModel):
    id: str
    name: str
    description: str
    role: str
    icon_type: str | None = None
    icon: str | None = None
    icon_background: str | None = None
    scope: str
    source: str
    status: str
    app_id: str | None = None
    active_config_has_model: bool
    active_config_is_published: bool
    created_by: str | None = None
    updated_by: str | None = None
    created_at: int
    updated_at: int

    @field_validator("created_at", "updated_at", mode="before")
    @classmethod
    def _normalize_timestamp(cls, value: Any) -> Any:
        return to_timestamp(value)


class AgentAppDetailResponse(RosterAgentResponse):
    mode: str = "agent"
    enable_site: bool = True
    enable_api: bool = True
    # True once the agent has been published at least once. Unlike
    # active_config_is_published (the draft-dirty flag, reset on every draft edit),
    # published access surfaces (Service API / Web App / triggers) keep working
    # after later draft edits, so UI gating must read this field instead.
    # Backed by Agent.last_published_at — set only by the publish path.
    has_published_config: bool = False
    bound_agent_id: str | None = None
    backing_app_id: str | None = None
    hidden_app_backed: bool = False
    debug_conversation_has_messages: bool = False
    debug_conversation_id: str | None = None
    debug_conversation_message_count: int = 0
    access_mode: str | None = None
    api_base_url: str | None = None
    icon_url: str | None = None
    # Runtime node the Agent App is bound to (read-only in the edit flow). None
    # when the agent has no backing app or no node binding yet.
    node: AgentNodeInfoResponse | None = None
    # Backing App.maintainer (owner account id) — the detail-page access-control
    # button uses it to resolve who may manage the web app's access policy.
    maintainer: str | None = None

    max_active_requests: int | None = None
    model_config_: dict[str, Any] | None = Field(default=None, alias="model_config")
    permission_keys: list[str] = Field(default_factory=list)
    # Typed so the exported OpenAPI carries the real Site shape (code, brand,
    # colors, app_base_url) the detail-page WebApp share card reads, instead of
    # an opaque dict. Populated from the backing App's Site in _agent_detail_payload.
    site: AppDetailSiteResponse | None = None
    tags: list[dict[str, Any]] = Field(default_factory=list)
    tracing: Any | None = None
    use_icon_as_answer_icon: bool | None = None
    workflow: dict[str, Any] | None = None


class RosterAgentListResponse(ResponseModel):
    data: list[RosterAgentResponse]
    has_more: bool
    limit: int
    page: int


class ComposerDraftResponse(ResponseModel):
    id: str
    updated_at: int

    @field_validator("updated_at", mode="before")
    @classmethod
    def _normalize_timestamp(cls, value: Any) -> Any:
        return to_timestamp(value)


class ComposerResponse(ResponseModel):
    # Structured (not dict[str, Any]) so the exported OpenAPI carries the full
    # AgentSoulConfig shape — including AgentSoulSdkConfig.allowed_tools — and the
    # front-end contracts regenerate with real types. The *request* payload stays
    # dict[str, Any] on purpose: structural validation lives in save_composer,
    # which translates it into a business 422, and moving that check to the entry
    # would degrade the error contract to a raw 400 (see agent-config-injection).
    agent_soul: AgentSoulConfig
    active_config_snapshot: dict[str, Any] | None = None
    active_config_is_published: bool = False
    draft: ComposerDraftResponse | None = None
    runtime_ready: bool


class ComposerSaveResponse(ResponseModel):
    snapshot_id: str
    version: int
    runtime_ready: bool


class PublishResponse(ResponseModel):
    snapshot_id: str
    version: int
    published: bool


register_schema_models(console_ns, RosterAgentListQuery, AgentAppCreatePayload, AgentUpdatePayload, ComposerSavePayload)
register_response_schema_models(
    console_ns,
    RosterAgentResponse,
    AgentNodeInfoResponse,
    AgentAppDetailResponse,
    RosterAgentListResponse,
    ComposerDraftResponse,
    ComposerResponse,
    ComposerSaveResponse,
    PublishResponse,
)


def _agent_detail_payload(
    agent: Any,
    *,
    session: Session,
    permission_keys: list[str] | None = None,
) -> dict[str, Any]:
    payload = dump_response(AgentAppDetailResponse, agent)
    payload["bound_agent_id"] = payload["id"]
    payload["has_published_config"] = getattr(agent, "last_published_at", None) is not None
    payload["icon_url"] = build_icon_url(payload.get("icon_type"), payload.get("icon"))
    payload["permission_keys"] = permission_keys or []
    payload["node"] = _agent_node_payload(agent, session=session)

    app = _backing_app(agent, session=session)
    payload["enable_api"] = bool(app and app.enable_api)
    payload["api_base_url"] = app.api_base_url if app is not None else None
    payload["site"] = _agent_site_payload(app, session=session)
    payload["maintainer"] = app.maintainer if app is not None else None
    return payload


def _backing_app(agent: Any, *, session: Session) -> App | None:
    app_id = getattr(agent, "app_id", None)
    if not app_id:
        return None
    return session.get(App, app_id)


def _agent_site_payload(app: App | None, *, session: Session) -> dict[str, Any] | None:
    """Serialize the backing App's Site — the /agent/{code} web share the detail
    page's WebApp card links to. An agent without a bound app has no web share."""
    if app is None:
        return None
    site = app.site_with_session(session=session)
    if site is None:
        return None
    return AppDetailSiteResponse.model_validate(site, from_attributes=True).model_dump(mode="json")


def _agent_node_payload(agent: Any, *, session: Session) -> dict[str, Any] | None:
    """Serialize the runtime node the Agent App is bound to (read-only view).

    The binding row keys on ``app_id`` and holds ``node_id``; the ``nodes`` table
    supplies the human-facing ``display_name``. An agent without a backing app or
    a binding (pre-placement) yields None.
    """
    app_id = getattr(agent, "app_id", None)
    if not app_id:
        return None
    binding = session.get(AgentAppNodeBinding, app_id)
    if binding is None:
        return None
    node = session.get(Node, binding.node_id)
    if node is not None:
        display_name = node.display_name or node.node_id
    else:
        display_name = binding.node_id
    return {"node_id": binding.node_id, "display_name": display_name}


@console_ns.route("/agent")
class RosterAgentListApi(Resource):
    @console_ns.doc("list_roster_agents")
    @console_ns.doc(description="List workspace-visible roster agents for the current tenant")
    @console_ns.doc(params=query_params_from_model(RosterAgentListQuery))
    @console_ns.response(200, "Roster agents listed", console_ns.models[RosterAgentListResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        try:
            query = RosterAgentListQuery.model_validate(request.args.to_dict(flat=True))
        except ValidationError as exc:
            raise InvalidArgumentError("Invalid roster list query.") from exc
        with session_factory.create_session() as session:
            agents, has_more = list_roster_agents(
                session=session,
                tenant_id=current_user.current_tenant_id,
                limit=query.limit,
                page=query.page,
                sort_by=query.sort_by,
                name=query.name,
                is_created_by_me=query.is_created_by_me,
                account_id=current_user.id,
            )
            return (
                dump_response(
                    RosterAgentListResponse,
                    {"data": agents, "has_more": has_more, "limit": query.limit, "page": query.page},
                ),
                200,
            )

    @console_ns.doc("create_roster_agent")
    @console_ns.doc(description="Create an Agent App and return its backing roster Agent")
    @console_ns.expect(console_ns.models[AgentAppCreatePayload.__name__])
    @console_ns.response(201, "Agent created", console_ns.models[AgentAppDetailResponse.__name__])
    @console_ns.response(403, "Insufficient permissions")
    @console_ns.response(400, "Invalid request parameters")
    @setup_required
    @login_required
    @account_initialization_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_CREATE_AND_MANAGEMENT, resource_required=False)
    @cloud_edition_billing_resource_check("apps")
    @edit_permission_required
    @with_current_user
    def post(self, current_user: Account):
        payload = AgentAppCreatePayload.model_validate(request.get_json() or {})
        if not payload.node_id:
            raise AgentNodeRequiredHTTPError()
        params = CreateAppParams(
            name=payload.name,
            description=payload.description,
            mode="agent",
            agent_role=payload.role or "",
            icon_type=payload.icon_type,
            icon=payload.icon,
            icon_background=payload.icon_background,
            node_id=payload.node_id,
        )

        with session_factory.create_session() as session:
            app = AppService().create_app(current_user.current_tenant_id, params, current_user, session=session)
            app_id = str(app.id)
            if dify_config.RBAC_ENABLED:
                enterprise_rbac_service.RBACService.AppAccess.replace_whitelist(
                    tenant_id=str(current_user.current_tenant_id),
                    account_id=current_user.id,
                    app_id=app_id,
                    payload=enterprise_rbac_service.ReplaceMemberBindings(scope=RBACResourceWhitelistScope.ALL),
                )
            permission_keys_map = enterprise_rbac_service.RBACService.AppPermissions.batch_get(
                str(current_user.current_tenant_id),
                current_user.id,
                [app_id],
                session=session,
            )
            agent = get_roster_agent_by_app_id(
                session=session,
                tenant_id=current_user.current_tenant_id,
                app_id=app_id,
            )
            if agent is None:
                raise NotFound("Agent not found")

            response = _agent_detail_payload(
                agent,
                session=session,
                permission_keys=permission_keys_map.get(app_id, []),
            )
            response["max_active_requests"] = app.max_active_requests
            response["api_base_url"] = app.api_base_url

        if dify_config.RBAC_ENABLED:
            initialize_created_app_rbac_access_task.delay(
                current_user.current_tenant_id,
                current_user.id,
                app_id=app_id,
            )
        return response, 201


@console_ns.route("/agent/<uuid:agent_id>")
class RosterAgentDetailApi(Resource):
    @console_ns.doc("get_roster_agent")
    @console_ns.doc(description="Get a single roster agent under the current tenant")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.response(200, "Roster agent retrieved", console_ns.models[AgentAppDetailResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        with session_factory.create_session() as session:
            agent = get_roster_agent(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if agent is None:
                raise NotFound("Agent not found")
            permission_keys: list[str] = []
            if agent.app_id:
                permission_keys = enterprise_rbac_service.RBACService.AppPermissions.batch_get(
                    str(current_user.current_tenant_id),
                    current_user.id,
                    [str(agent.app_id)],
                    session=session,
                ).get(str(agent.app_id), [])
            return _agent_detail_payload(agent, session=session, permission_keys=permission_keys), 200

    @console_ns.doc("update_roster_agent")
    @console_ns.doc(description="Update a roster agent's name, description, and role")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.expect(console_ns.models[AgentUpdatePayload.__name__])
    @console_ns.response(200, "Agent updated", console_ns.models[AgentAppDetailResponse.__name__])
    @console_ns.response(404, "Agent not found")
    @console_ns.response(409, "Agent name conflict")
    @setup_required
    @login_required
    @account_initialization_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_EDIT)
    @edit_permission_required
    @with_current_user
    def patch(self, current_user: Account, agent_id: UUID):
        # Name/description/role are the editable identity fields; the runtime node
        # is read-only (see the `node` field on the detail response) and is not
        # touched here — it stays on the `agent_app_node_bindings` row.
        payload = AgentUpdatePayload.model_validate(request.get_json() or {})
        with session_factory.create_session() as session:
            try:
                agent = update_agent(
                    session=session,
                    tenant_id=current_user.current_tenant_id,
                    agent_id=str(agent_id),
                    name=payload.name,
                    description=payload.description,
                    role=payload.role,
                    account_id=current_user.id,
                )
            except RosterAgentNotFoundError:
                raise NotFound("Agent not found")
            except AgentNameConflictError as exc:
                raise AgentNameConflictHTTPError() from exc
            permission_keys: list[str] = []
            if agent.app_id:
                permission_keys = enterprise_rbac_service.RBACService.AppPermissions.batch_get(
                    str(current_user.current_tenant_id),
                    current_user.id,
                    [str(agent.app_id)],
                    session=session,
                ).get(str(agent.app_id), [])
            return _agent_detail_payload(agent, session=session, permission_keys=permission_keys), 200

    @console_ns.doc("delete_roster_agent")
    @console_ns.doc(description="Delete an Agent App by its roster agent id")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.response(204, "Agent deleted")
    @console_ns.response(403, "Insufficient permissions")
    @console_ns.response(404, "Agent not found")
    @setup_required
    @login_required
    @account_initialization_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_DELETE)
    @edit_permission_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID):
        # An Agent is a mode=agent App; deleting the agent deletes that App.
        # The backing App is resolved server-side under the tenant owner chain
        # (never from a client-supplied app id), and AppService.delete_app runs
        # the same cascade as app deletion — including the agent_app_instances /
        # Redis water-mark teardown symmetric to provisioning.
        with session_factory.create_session() as session:
            app = resolve_runtime_app(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if app is None:
                raise NotFound("Agent not found")
            AppService().delete_app(app, session=session)
        return "", 204


@console_ns.route("/agent/<uuid:agent_id>/composer")
class RosterAgentComposerApi(Resource):
    @console_ns.doc("get_roster_agent_composer")
    @console_ns.doc(description="Read the active composer configuration for a roster agent")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.response(200, "Composer configuration retrieved", console_ns.models[ComposerResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        with session_factory.create_session() as session:
            composer = get_composer(
                session=session,
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
            if composer is None:
                raise NotFound("Agent not found")
            return dump_response(ComposerResponse, composer), 200

    @console_ns.doc("save_roster_agent_composer")
    @console_ns.doc(description="Save the shared composer draft without publishing it")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.expect(console_ns.models[ComposerSavePayload.__name__])
    @console_ns.response(200, "Composer configuration saved", console_ns.models[ComposerSaveResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def put(self, current_user: Account, agent_id: UUID):
        payload = ComposerSavePayload.model_validate(request.get_json() or {})
        rebuild_app_id: str | None = None
        with session_factory.create_session() as session:
            try:
                result = save_composer(
                    session=session,
                    tenant_id=current_user.current_tenant_id,
                    agent_id=str(agent_id),
                    account_id=current_user.id,
                    soul=payload.agent_soul,
                )
            except RosterAgentNotFoundError:
                raise NotFound("Agent not found")
            except UnsupportedRuntimeConfigError as exc:
                raise UnsupportedRuntimeConfigHTTPError(str(exc))
            except ModelCredentialUnavailableError as exc:
                raise ModelCredentialUnavailableHTTPError(str(exc))
            except AgentConfigNotReadyError as exc:
                raise AgentConfigNotReadyHTTPError(str(exc))
            # A changed draft rebuilds only the preview container. The published
            # pointer is unchanged, so production is not rebuilt here.
            if result.get("created"):
                app = resolve_runtime_app(
                    session=session, tenant_id=current_user.current_tenant_id, agent_id=str(agent_id)
                )
                rebuild_app_id = app.id if app is not None else None
        if rebuild_app_id is not None:
            # A composer save is a preview-surface action; the published container is
            # rebuilt on publish (a separate path), so the role is explicit here.
            _queue_runtime_refresh(rebuild_app_id, "preview")
        return dump_response(ComposerSaveResponse, result), 200


@console_ns.route("/agent/<uuid:agent_id>/publish")
class RosterAgentPublishApi(Resource):
    @console_ns.doc("publish_roster_agent")
    @console_ns.doc(description="Publish a roster agent's active configuration so its web app can serve it")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.response(200, "Agent published", console_ns.models[PublishResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        publish_app_id: str | None = None
        with session_factory.create_session() as session:
            try:
                result = publish_agent(
                    session=session,
                    tenant_id=current_user.current_tenant_id,
                    agent_id=str(agent_id),
                    account_id=current_user.id,
                )
            except RosterAgentNotFoundError:
                raise NotFound("Agent not found")
            except ModelCredentialUnavailableError as exc:
                raise ModelCredentialUnavailableHTTPError(str(exc))
            except AgentConfigNotReadyError as exc:
                raise AgentConfigNotReadyHTTPError(str(exc))
            # Always rebuild the published container. created is false when the
            # draft already matches the published snapshot; the fingerprint check
            # then no-ops. Resolve the app under the tenant owner chain.
            app = resolve_runtime_app(session=session, tenant_id=current_user.current_tenant_id, agent_id=str(agent_id))
            publish_app_id = app.id if app is not None else None
        if publish_app_id is not None:
            _queue_runtime_refresh(publish_app_id, "published")
        return dump_response(PublishResponse, result), 200

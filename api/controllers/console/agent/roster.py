"""Console HTTP surface for the Agent Roster and Composer (P0).

These endpoints are keyed by ``agent_id`` only. The tenant owner chain is
resolved server-side from ``current_user.current_tenant_id``; clients never
supply ``tenant_id``, ``app_id``, or ``config_snapshot_id``. The controllers
stay thin: parse input, call the roster service, serialize or translate errors.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field, field_validator
from werkzeug.exceptions import NotFound

from controllers.common.schema import (
    query_params_from_model,
    register_response_schema_models,
    register_schema_models,
)
from controllers.console import console_ns
from controllers.console.agent.error import (
    AgentConfigNotReadyHTTPError,
    UnsupportedRuntimeConfigHTTPError,
)
from controllers.console.wraps import (
    account_initialization_required,
    edit_permission_required,
    setup_required,
    with_current_user,
)
from core.db.session_factory import session_factory
from fields.base import ResponseModel
from libs.helper import dump_response, to_timestamp
from libs.login import login_required
from models import Account
from services.agent_roster_service import (
    AgentConfigNotReadyError,
    RosterAgentNotFoundError,
    UnsupportedRuntimeConfigError,
    get_composer,
    get_roster_agent,
    list_roster_agents,
    save_composer,
)


class RosterAgentListQuery(BaseModel):
    page: int = Field(default=1, ge=1, description="Page number")
    limit: int = Field(default=20, ge=1, le=100, description="Page size (1-100)")
    sort_by: str = Field(default="-updated_at", description="Sort key for the roster toolbar")
    name: str | None = Field(default=None, description="Filter by agent name substring")
    is_created_by_me: bool = Field(default=False, description="Only agents created by the current account")


class ComposerSavePayload(BaseModel):
    agent_soul: dict[str, Any] = Field(..., description="Agent Soul configuration to persist")
    variant: str = Field(default="agent_app", description="Composer variant; P0 only supports agent_app")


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


class RosterAgentListResponse(ResponseModel):
    data: list[RosterAgentResponse]
    has_more: bool
    limit: int
    page: int


class ComposerResponse(ResponseModel):
    agent_soul: dict[str, Any]
    active_config_snapshot: dict[str, Any] | None = None
    runtime_ready: bool


class ComposerSaveResponse(ResponseModel):
    snapshot_id: str
    version: int
    runtime_ready: bool


register_schema_models(console_ns, RosterAgentListQuery, ComposerSavePayload)
register_response_schema_models(
    console_ns,
    RosterAgentResponse,
    RosterAgentListResponse,
    ComposerResponse,
    ComposerSaveResponse,
)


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
        query = RosterAgentListQuery.model_validate(request.args.to_dict(flat=True))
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


@console_ns.route("/agent/<uuid:agent_id>")
class RosterAgentDetailApi(Resource):
    @console_ns.doc("get_roster_agent")
    @console_ns.doc(description="Get a single roster agent under the current tenant")
    @console_ns.doc(params={"agent_id": "Agent ID"})
    @console_ns.response(200, "Roster agent retrieved", console_ns.models[RosterAgentResponse.__name__])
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
            return dump_response(RosterAgentResponse, agent), 200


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
    @console_ns.doc(description="Save and activate a new composer configuration for a roster agent")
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
            except AgentConfigNotReadyError as exc:
                raise AgentConfigNotReadyHTTPError(str(exc))
            return dump_response(ComposerSaveResponse, result), 200

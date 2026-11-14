"""Console Preview transport for Agent Session Management (catalog + groups).

The management endpoints share the runtime's authorization scope derivation with
the sibling runtime controller: the console account's tenant + the route's
``agent_id`` are bound into a ``RuntimeRequest`` once, and the service derives the
trusted ``(tenant_id, app_id, runtime_role=preview)`` scope from it. Every
mutation carries the opaque revision via ``If-Match``; the service's CAS maps a
stale revision to ``session_version_conflict`` (409).
"""

from __future__ import annotations

from uuid import UUID

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict

from controllers.common.agent_session_wire import (
    AgentSessionCountsResponse,
    AgentSessionGroupListResponse,
    AgentSessionGroupResponse,
    AgentSessionPageResponse,
    AgentSessionSummaryResponse,
    ClearArchivedResultResponse,
    NewGroupFromSessionResponse,
    agent_session_group_list_to_wire,
    agent_session_group_to_wire,
    agent_session_page_to_wire,
    agent_session_summary_to_wire,
    clear_archived_to_wire,
    new_group_from_session_to_wire,
)
from controllers.common.schema import register_response_schema_models, register_schema_models
from controllers.common.session_management_http import (
    parse_if_match_revision,
    translate_session_management_fault,
)
from controllers.console import console_ns
from controllers.console.agent.preview_sessions import _runtime_request, build_session_service
from controllers.console.wraps import account_initialization_required, setup_required, with_current_user
from core.agent_sdk.application.session_management.contracts import AgentSessionStatus, GroupFilter
from libs.login import login_required
from models import Account


class PreviewRenameSessionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str


class PreviewMoveSessionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str | None = None


class PreviewGroupNamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


register_schema_models(
    console_ns,
    PreviewRenameSessionPayload,
    PreviewMoveSessionPayload,
    PreviewGroupNamePayload,
)
register_response_schema_models(
    console_ns,
    AgentSessionSummaryResponse,
    AgentSessionCountsResponse,
    AgentSessionPageResponse,
    AgentSessionGroupResponse,
    AgentSessionGroupListResponse,
    ClearArchivedResultResponse,
    NewGroupFromSessionResponse,
)


def _catalog_filters() -> dict:
    """Parse the ``/sessions/catalog`` query string into ``list_catalog`` kwargs."""
    args = request.args
    query = (args.get("q") or "").strip() or None

    status_raw = args.get("status", "active")
    status = AgentSessionStatus.ARCHIVED if status_raw == "archived" else AgentSessionStatus.ACTIVE

    group_filter = GroupFilter.ALL
    group_id = None
    raw_group_id = args.get("group_id")
    if raw_group_id == "ungrouped":
        group_filter = GroupFilter.UNGROUPED
    elif raw_group_id:
        group_filter = GroupFilter.GROUP
        group_id = raw_group_id

    unread_raw = args.get("unread")
    unread = None
    if unread_raw is not None:
        unread = unread_raw.lower() in {"true", "1", "yes"}

    try:
        limit = int(args.get("limit", "50"))
    except (TypeError, ValueError):
        limit = 50

    return {
        "status": status,
        "query": query,
        "group_filter": group_filter,
        "group_id": group_id,
        "unread": unread,
        "limit": limit,
        "cursor": args.get("cursor"),
    }


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/catalog")
class PreviewSessionCatalogApi(Resource):
    @console_ns.response(200, "Session catalog page", console_ns.models[AgentSessionPageResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        page = translate_session_management_fault(
            lambda: build_session_service().list_catalog(
                _runtime_request(current_user, agent_id), **_catalog_filters()
            )
        )
        return agent_session_page_to_wire(page).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>")
class PreviewSessionManageApi(Resource):
    @console_ns.expect(console_ns.models[PreviewRenameSessionPayload.__name__])
    @console_ns.response(200, "Session renamed", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def patch(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewRenameSessionPayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().rename_session(
                _runtime_request(current_user, agent_id), session_id, payload.title, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200

    @console_ns.response(204, "Session deleted")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        translate_session_management_fault(
            lambda: build_session_service().delete_session(
                _runtime_request(current_user, agent_id), session_id, revision
            )
        )
        return "", 204


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/archive")
class PreviewSessionArchiveApi(Resource):
    @console_ns.response(200, "Session archived", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().archive(
                _runtime_request(current_user, agent_id), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/unarchive")
class PreviewSessionUnarchiveApi(Resource):
    @console_ns.response(200, "Session unarchived", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().unarchive(
                _runtime_request(current_user, agent_id), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/mark-read")
class PreviewSessionMarkReadApi(Resource):
    @console_ns.response(200, "Session marked read", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().mark_read(
                _runtime_request(current_user, agent_id), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/mark-unread")
class PreviewSessionMarkUnreadApi(Resource):
    @console_ns.response(200, "Session marked unread", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().mark_unread(
                _runtime_request(current_user, agent_id), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/group")
class PreviewSessionGroupApi(Resource):
    @console_ns.expect(console_ns.models[PreviewMoveSessionPayload.__name__])
    @console_ns.response(200, "Session group updated", console_ns.models[AgentSessionSummaryResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewMoveSessionPayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        runtime_request = _runtime_request(current_user, agent_id)
        service = build_session_service()
        if payload.group_id is None:
            summary = translate_session_management_fault(
                lambda: service.remove_from_group(runtime_request, session_id, revision)
            )
        else:
            summary = translate_session_management_fault(
                lambda: service.add_to_group(runtime_request, session_id, payload.group_id, revision)
            )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/new-group")
class PreviewSessionNewGroupApi(Resource):
    @console_ns.expect(console_ns.models[PreviewGroupNamePayload.__name__])
    @console_ns.response(200, "Group created from session", console_ns.models[NewGroupFromSessionResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, session_id: str):
        payload = PreviewGroupNamePayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        result = translate_session_management_fault(
            lambda: build_session_service().new_group_from_session(
                _runtime_request(current_user, agent_id), session_id, payload.name, revision
            )
        )
        return new_group_from_session_to_wire(result).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/session-groups")
class PreviewSessionGroupsApi(Resource):
    @console_ns.expect(console_ns.models[PreviewGroupNamePayload.__name__])
    @console_ns.response(201, "Group created", console_ns.models[AgentSessionGroupResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = PreviewGroupNamePayload.model_validate(request.get_json() or {})
        group = translate_session_management_fault(
            lambda: build_session_service().create_group(_runtime_request(current_user, agent_id), payload.name)
        )
        return agent_session_group_to_wire(group).model_dump(mode="json"), 201

    @console_ns.response(200, "Groups listed", console_ns.models[AgentSessionGroupListResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        groups = translate_session_management_fault(
            lambda: build_session_service().list_groups(_runtime_request(current_user, agent_id))
        )
        return agent_session_group_list_to_wire(groups).model_dump(mode="json"), 200


@console_ns.route("/agent/<uuid:agent_id>/preview/session-groups/<uuid:group_id>")
class PreviewSessionGroupItemApi(Resource):
    @console_ns.expect(console_ns.models[PreviewGroupNamePayload.__name__])
    @console_ns.response(200, "Group renamed", console_ns.models[AgentSessionGroupResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def patch(self, current_user: Account, agent_id: UUID, group_id: UUID):
        payload = PreviewGroupNamePayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        group = translate_session_management_fault(
            lambda: build_session_service().rename_group(
                _runtime_request(current_user, agent_id), str(group_id), payload.name, revision
            )
        )
        return agent_session_group_to_wire(group).model_dump(mode="json"), 200

    @console_ns.response(204, "Group deleted")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID, group_id: UUID):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        translate_session_management_fault(
            lambda: build_session_service().delete_group(
                _runtime_request(current_user, agent_id), str(group_id), revision
            )
        )
        return "", 204


@console_ns.route("/agent/<uuid:agent_id>/preview/session-groups/<uuid:group_id>/sessions")
class PreviewSessionGroupSessionsApi(Resource):
    @console_ns.response(201, "Group-scoped draft session created")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, group_id: UUID):
        session_id = translate_session_management_fault(
            lambda: build_session_service().create_in_group(
                _runtime_request(current_user, agent_id), str(group_id)
            )
        )
        return {"session_id": session_id}, 201


@console_ns.route("/agent/<uuid:agent_id>/preview/archived-sessions:clear")
class PreviewArchivedSessionsClearApi(Resource):
    @console_ns.response(200, "Archived partition cleared", console_ns.models[ClearArchivedResultResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        result = translate_session_management_fault(
            lambda: build_session_service().clear_archived(_runtime_request(current_user, agent_id))
        )
        return clear_archived_to_wire(result).model_dump(mode="json"), 200

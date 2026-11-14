"""Published Web transport for Agent Session Management (catalog + groups).

Mirrors the Console (Preview) management surface, but the authorization scope is
derived from the authenticated App + EndUser (``runtime_role=published``) rather
than a console account. The Web and Service surfaces share the same App +
published Catalog and groups, so no surface-specific identity leaks into the
management endpoints here.
"""

from __future__ import annotations

from uuid import UUID

from flask import request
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
from controllers.web import web_ns
from controllers.web.agent_sessions import _published_request, build_session_service
from controllers.web.wraps import WebApiResource
from core.agent_sdk.application.session_management.contracts import AgentSessionStatus, GroupFilter
from models import App, EndUser


class PublishedRenameSessionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str


class PublishedMoveSessionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_id: str | None = None


class PublishedGroupNamePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


register_schema_models(
    web_ns,
    PublishedRenameSessionPayload,
    PublishedMoveSessionPayload,
    PublishedGroupNamePayload,
)
register_response_schema_models(
    web_ns,
    AgentSessionSummaryResponse,
    AgentSessionCountsResponse,
    AgentSessionPageResponse,
    AgentSessionGroupResponse,
    AgentSessionGroupListResponse,
    ClearArchivedResultResponse,
    NewGroupFromSessionResponse,
)


def _catalog_filters() -> dict:
    """Parse the ``/agent/sessions/catalog`` query string into ``list_catalog`` kwargs."""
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


@web_ns.route("/agent/sessions/catalog")
class PublishedSessionCatalogApi(WebApiResource):
    @web_ns.response(200, "Session catalog page", web_ns.models[AgentSessionPageResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        page = translate_session_management_fault(
            lambda: build_session_service().list_catalog(
                _published_request(app_model, end_user), **_catalog_filters()
            )
        )
        return agent_session_page_to_wire(page).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>")
class PublishedSessionManageApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedRenameSessionPayload.__name__])
    @web_ns.response(200, "Session renamed", web_ns.models[AgentSessionSummaryResponse.__name__])
    def patch(self, app_model: App, end_user: EndUser, session_id: str):
        payload = PublishedRenameSessionPayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().rename_session(
                _published_request(app_model, end_user), session_id, payload.title, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200

    @web_ns.response(204, "Session deleted")
    def delete(self, app_model: App, end_user: EndUser, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        translate_session_management_fault(
            lambda: build_session_service().delete_session(
                _published_request(app_model, end_user), session_id, revision
            )
        )
        return "", 204


@web_ns.route("/agent/sessions/<string:session_id>/archive")
class PublishedSessionArchiveApi(WebApiResource):
    @web_ns.response(200, "Session archived", web_ns.models[AgentSessionSummaryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().archive(
                _published_request(app_model, end_user), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/unarchive")
class PublishedSessionUnarchiveApi(WebApiResource):
    @web_ns.response(200, "Session unarchived", web_ns.models[AgentSessionSummaryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().unarchive(
                _published_request(app_model, end_user), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/mark-read")
class PublishedSessionMarkReadApi(WebApiResource):
    @web_ns.response(200, "Session marked read", web_ns.models[AgentSessionSummaryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().mark_read(
                _published_request(app_model, end_user), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/mark-unread")
class PublishedSessionMarkUnreadApi(WebApiResource):
    @web_ns.response(200, "Session marked unread", web_ns.models[AgentSessionSummaryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        summary = translate_session_management_fault(
            lambda: build_session_service().mark_unread(
                _published_request(app_model, end_user), session_id, revision
            )
        )
        return agent_session_summary_to_wire(summary).model_dump(mode="json"), 200


@web_ns.route("/agent/sessions/<string:session_id>/group")
class PublishedSessionGroupApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedMoveSessionPayload.__name__])
    @web_ns.response(200, "Session group updated", web_ns.models[AgentSessionSummaryResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        payload = PublishedMoveSessionPayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        runtime_request = _published_request(app_model, end_user)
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


@web_ns.route("/agent/sessions/<string:session_id>/new-group")
class PublishedSessionNewGroupApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedGroupNamePayload.__name__])
    @web_ns.response(200, "Group created from session", web_ns.models[NewGroupFromSessionResponse.__name__])
    def post(self, app_model: App, end_user: EndUser, session_id: str):
        payload = PublishedGroupNamePayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        result = translate_session_management_fault(
            lambda: build_session_service().new_group_from_session(
                _published_request(app_model, end_user), session_id, payload.name, revision
            )
        )
        return new_group_from_session_to_wire(result).model_dump(mode="json"), 200


@web_ns.route("/agent/session-groups")
class PublishedSessionGroupsApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedGroupNamePayload.__name__])
    @web_ns.response(201, "Group created", web_ns.models[AgentSessionGroupResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        payload = PublishedGroupNamePayload.model_validate(request.get_json() or {})
        group = translate_session_management_fault(
            lambda: build_session_service().create_group(_published_request(app_model, end_user), payload.name)
        )
        return agent_session_group_to_wire(group).model_dump(mode="json"), 201

    @web_ns.response(200, "Groups listed", web_ns.models[AgentSessionGroupListResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        groups = translate_session_management_fault(
            lambda: build_session_service().list_groups(_published_request(app_model, end_user))
        )
        return agent_session_group_list_to_wire(groups).model_dump(mode="json"), 200


@web_ns.route("/agent/session-groups/<uuid:group_id>")
class PublishedSessionGroupItemApi(WebApiResource):
    @web_ns.expect(web_ns.models[PublishedGroupNamePayload.__name__])
    @web_ns.response(200, "Group renamed", web_ns.models[AgentSessionGroupResponse.__name__])
    def patch(self, app_model: App, end_user: EndUser, group_id: UUID):
        payload = PublishedGroupNamePayload.model_validate(request.get_json() or {})
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        group = translate_session_management_fault(
            lambda: build_session_service().rename_group(
                _published_request(app_model, end_user), str(group_id), payload.name, revision
            )
        )
        return agent_session_group_to_wire(group).model_dump(mode="json"), 200

    @web_ns.response(204, "Group deleted")
    def delete(self, app_model: App, end_user: EndUser, group_id: UUID):
        revision = parse_if_match_revision(request.headers.get("If-Match"))
        translate_session_management_fault(
            lambda: build_session_service().delete_group(
                _published_request(app_model, end_user), str(group_id), revision
            )
        )
        return "", 204


@web_ns.route("/agent/session-groups/<uuid:group_id>/sessions")
class PublishedSessionGroupSessionsApi(WebApiResource):
    @web_ns.response(201, "Group-scoped draft session created")
    def post(self, app_model: App, end_user: EndUser, group_id: UUID):
        session_id = translate_session_management_fault(
            lambda: build_session_service().create_in_group(
                _published_request(app_model, end_user), str(group_id)
            )
        )
        return {"session_id": session_id}, 201


@web_ns.route("/agent/archived-sessions:clear")
class PublishedArchivedSessionsClearApi(WebApiResource):
    @web_ns.response(200, "Archived partition cleared", web_ns.models[ClearArchivedResultResponse.__name__])
    def post(self, app_model: App, end_user: EndUser):
        result = translate_session_management_fault(
            lambda: build_session_service().clear_archived(_published_request(app_model, end_user))
        )
        return clear_archived_to_wire(result).model_dump(mode="json"), 200

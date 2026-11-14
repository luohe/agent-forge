"""Published (Web) Agent Session Management controller characterization."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from controllers.common.session_management_http import SessionManagementHTTPError
from controllers.web import web_ns
from controllers.web.agent_session_management import (
    PublishedArchivedSessionsClearApi,
    PublishedSessionArchiveApi,
    PublishedSessionCatalogApi,
    PublishedSessionGroupApi,
    PublishedSessionGroupItemApi,
    PublishedSessionGroupSessionsApi,
    PublishedSessionGroupsApi,
    PublishedSessionManageApi,
    PublishedSessionMarkReadApi,
    PublishedSessionMarkUnreadApi,
    PublishedSessionNewGroupApi,
    PublishedSessionUnarchiveApi,
)
from core.agent_sdk.application.session_management.contracts import (
    AgentSessionCounts,
    AgentSessionGroup,
    AgentSessionPage,
    AgentSessionStatus,
    AgentSessionSummary,
    ClearArchivedResult,
    NewGroupFromSessionResult,
    RunStatus,
)
from core.agent_sdk.application.session_management.errors import SessionVersionConflict

SESSION_ID = "11111111-1111-1111-1111-111111111111"
GROUP_ID = "22222222-2222-2222-2222-222222222222"
NOW = datetime(2026, 1, 2, 3, 4, 5)


def _summary() -> AgentSessionSummary:
    return AgentSessionSummary(
        id=SESSION_ID,
        title="hello",
        status=AgentSessionStatus.ACTIVE,
        run_status=RunStatus.IDLE,
        group_id=None,
        unread=False,
        revision=3,
        last_activity_at=NOW,
        created_at=NOW,
        updated_at=NOW,
        archived_at=None,
        auto_archived=None,
        transcript_status="available",
    )


def _group() -> AgentSessionGroup:
    return AgentSessionGroup(
        id=GROUP_ID,
        name="releases",
        revision=7,
        session_count=1,
        created_at=NOW,
        updated_at=NOW,
    )


def _app() -> SimpleNamespace:
    return SimpleNamespace(id="app-a", tenant_id="tenant-a")


def _end_user() -> SimpleNamespace:
    return SimpleNamespace(id="end-user-a", tenant_id="tenant-a")


def _urls_for(resource: type) -> set[str]:
    return {url for route in web_ns.resources if route.resource is resource for url in route.urls}


def _service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr(
        "controllers.web.agent_session_management.build_session_service",
        Mock(return_value=service),
    )
    return service


def test_management_routes_registered() -> None:
    assert _urls_for(PublishedSessionCatalogApi) == {"/agent/sessions/catalog"}
    assert _urls_for(PublishedSessionManageApi) == {"/agent/sessions/<string:session_id>"}
    assert _urls_for(PublishedSessionGroupApi) == {"/agent/sessions/<string:session_id>/group"}
    assert _urls_for(PublishedSessionNewGroupApi) == {"/agent/sessions/<string:session_id>/new-group"}
    assert _urls_for(PublishedSessionGroupsApi) == {"/agent/session-groups"}
    assert _urls_for(PublishedSessionGroupItemApi) == {"/agent/session-groups/<uuid:group_id>"}
    assert _urls_for(PublishedSessionGroupSessionsApi) == {"/agent/session-groups/<uuid:group_id>/sessions"}
    assert _urls_for(PublishedArchivedSessionsClearApi) == {"/agent/archived-sessions:clear"}


def test_session_id_routes_accept_opaque_non_uuid() -> None:
    """P3-10: session_id 是不透明字符串,路由必须是 <string:...> 而非 <uuid:...>。"""
    session_id_resources = {
        PublishedSessionManageApi,
        PublishedSessionArchiveApi,
        PublishedSessionUnarchiveApi,
        PublishedSessionMarkReadApi,
        PublishedSessionMarkUnreadApi,
        PublishedSessionGroupApi,
        PublishedSessionNewGroupApi,
    }
    for resource in session_id_resources:
        urls = _urls_for(resource)
        assert urls, f"{resource.__name__} 未注册路由"
        for url in urls:
            assert "<string:session_id>" in url, f"{resource.__name__} 的路由仍不是 string: {url}"
            assert "<uuid:session_id>" not in url


def test_catalog_parses_filters_and_returns_wire_page(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.list_catalog.return_value = AgentSessionPage(
        items=[_summary()],
        next_cursor=None,
        has_more=False,
        counts=AgentSessionCounts(active_count=1, ungrouped_count=1, archived_count=0),
    )

    with app.test_request_context(
        f"/api/agent/sessions/catalog?status=archived&group_id={GROUP_ID}&unread=1&limit=10&cursor=c"
    ):
        body, status = PublishedSessionCatalogApi().get(_app(), _end_user())

    assert status == 200
    assert body["items"][0]["id"] == SESSION_ID
    runtime_request, kwargs = service.list_catalog.call_args.args[0], service.list_catalog.call_args.kwargs
    assert runtime_request.role.value == "published"
    assert runtime_request.principal.authenticated_app_id == "app-a"
    assert kwargs["status"] is AgentSessionStatus.ARCHIVED
    assert kwargs["group_filter"] == "group"
    assert kwargs["group_id"] == GROUP_ID
    assert kwargs["unread"] is True
    assert kwargs["limit"] == 10
    assert kwargs["cursor"] == "c"


def test_rename_parses_if_match_and_calls_service(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_session.return_value = _summary()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}",
        method="PATCH",
        json={"title": "new title"},
        headers={"If-Match": "3"},
    ):
        body, status = PublishedSessionManageApi().patch(_app(), _end_user(), SESSION_ID)

    assert status == 200
    assert body["title"] == "hello"
    _, session_id, title, revision = service.rename_session.call_args.args
    assert session_id == SESSION_ID
    assert title == "new title"
    assert revision == 3


def test_delete_returns_204(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}",
        method="DELETE",
        headers={"If-Match": "3"},
    ):
        body, status = PublishedSessionManageApi().delete(_app(), _end_user(), SESSION_ID)

    assert (body, status) == ("", 204)
    assert service.delete_session.call_args.args[2] == 3


def test_group_post_removes_when_group_id_absent(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.remove_from_group.return_value = _summary()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/group",
        method="POST",
        json={"group_id": None},
        headers={"If-Match": "3"},
    ):
        PublishedSessionGroupApi().post(_app(), _end_user(), SESSION_ID)

    service.remove_from_group.assert_called_once()
    service.add_to_group.assert_not_called()


def test_group_post_adds_when_group_id_present(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.add_to_group.return_value = _summary()

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/group",
        method="POST",
        json={"group_id": GROUP_ID},
        headers={"If-Match": "3"},
    ):
        PublishedSessionGroupApi().post(_app(), _end_user(), SESSION_ID)

    assert service.add_to_group.call_args.args[2] == GROUP_ID
    service.remove_from_group.assert_not_called()


def test_new_group_from_session(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.new_group_from_session.return_value = NewGroupFromSessionResult(
        group=_group(), session=_summary()
    )

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}/new-group",
        method="POST",
        json={"name": "releases"},
        headers={"If-Match": "3"},
    ):
        body, status = PublishedSessionNewGroupApi().post(_app(), _end_user(), SESSION_ID)

    assert status == 200
    assert body["group"]["id"] == GROUP_ID


def test_groups_create_and_list(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create_group.return_value = _group()
    service.list_groups.return_value = type(
        "GroupList", (), {"items": [_group()], "counts": AgentSessionCounts()}
    )()

    with app.test_request_context("/api/agent/session-groups", method="POST", json={"name": "releases"}):
        body, status = PublishedSessionGroupsApi().post(_app(), _end_user())
    assert status == 201
    assert body["id"] == GROUP_ID

    with app.test_request_context("/api/agent/session-groups", method="GET"):
        body, status = PublishedSessionGroupsApi().get(_app(), _end_user())
    assert status == 200
    assert body["items"][0]["id"] == GROUP_ID


def test_group_item_rename_and_delete(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_group.return_value = _group()

    with app.test_request_context(
        f"/api/agent/session-groups/{GROUP_ID}",
        method="PATCH",
        json={"name": "new name"},
        headers={"If-Match": "7"},
    ):
        body, status = PublishedSessionGroupItemApi().patch(_app(), _end_user(), GROUP_ID)
    assert status == 200
    assert service.rename_group.call_args.args[2] == "new name"

    with app.test_request_context(
        f"/api/agent/session-groups/{GROUP_ID}",
        method="DELETE",
        headers={"If-Match": "7"},
    ):
        body, status = PublishedSessionGroupItemApi().delete(_app(), _end_user(), GROUP_ID)
    assert (body, status) == ("", 204)


def test_group_scoped_draft_create(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create_in_group.return_value = SESSION_ID

    with app.test_request_context(f"/api/agent/session-groups/{GROUP_ID}/sessions", method="POST"):
        body, status = PublishedSessionGroupSessionsApi().post(_app(), _end_user(), GROUP_ID)

    assert (body, status) == ({"session_id": SESSION_ID}, 201)
    assert service.create_in_group.call_args.args[1] == GROUP_ID


def test_clear_archived(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.clear_archived.return_value = ClearArchivedResult(deleted=3, skipped_running=1)

    with app.test_request_context("/api/agent/archived-sessions:clear", method="POST"):
        body, status = PublishedArchivedSessionsClearApi().post(_app(), _end_user())

    assert (body, status) == ({"deleted": 3, "skipped_running": 1}, 200)


def test_management_fault_maps_to_http_error(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_session.side_effect = SessionVersionConflict("stale")

    with app.test_request_context(
        f"/api/agent/sessions/{SESSION_ID}",
        method="PATCH",
        json={"title": "x"},
        headers={"If-Match": "2"},
    ):
        with pytest.raises(SessionManagementHTTPError) as caught:
            PublishedSessionManageApi().patch(_app(), _end_user(), SESSION_ID)

    assert caught.value.code == 409
    assert caught.value.error_code == "session_version_conflict"

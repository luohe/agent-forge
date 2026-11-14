"""Console (Preview) Agent Session Management controller characterization."""

from __future__ import annotations

from datetime import datetime
from inspect import unwrap
from unittest.mock import Mock

import pytest

from controllers.common.session_management_http import SessionManagementHTTPError
from controllers.console import console_ns
from controllers.console.agent.preview_session_management import (
    PreviewArchivedSessionsClearApi,
    PreviewSessionArchiveApi,
    PreviewSessionCatalogApi,
    PreviewSessionGroupApi,
    PreviewSessionGroupItemApi,
    PreviewSessionGroupSessionsApi,
    PreviewSessionGroupsApi,
    PreviewSessionManageApi,
    PreviewSessionMarkReadApi,
    PreviewSessionMarkUnreadApi,
    PreviewSessionNewGroupApi,
    PreviewSessionUnarchiveApi,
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

AGENT_ID = "00000000-0000-0000-0000-0000000000a1"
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


def _urls_for(resource: type) -> set[str]:
    return {url for route in console_ns.resources if route.resource is resource for url in route.urls}


def _user() -> Mock:
    return Mock(id="account-a", current_tenant_id="tenant-a")


def _service(monkeypatch) -> Mock:
    service = Mock()
    monkeypatch.setattr(
        "controllers.console.agent.preview_session_management.build_session_service",
        Mock(return_value=service),
    )
    return service


def test_management_routes_registered() -> None:
    assert _urls_for(PreviewSessionCatalogApi) == {"/agent/<uuid:agent_id>/preview/sessions/catalog"}
    assert _urls_for(PreviewSessionManageApi) == {"/agent/<uuid:agent_id>/preview/sessions/<string:session_id>"}
    assert _urls_for(PreviewSessionArchiveApi) == {
        "/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/archive"
    }
    assert _urls_for(PreviewSessionGroupApi) == {"/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/group"}
    assert _urls_for(PreviewSessionNewGroupApi) == {
        "/agent/<uuid:agent_id>/preview/sessions/<string:session_id>/new-group"
    }
    assert _urls_for(PreviewSessionGroupsApi) == {"/agent/<uuid:agent_id>/preview/session-groups"}
    assert _urls_for(PreviewSessionGroupItemApi) == {"/agent/<uuid:agent_id>/preview/session-groups/<uuid:group_id>"}
    assert _urls_for(PreviewSessionGroupSessionsApi) == {
        "/agent/<uuid:agent_id>/preview/session-groups/<uuid:group_id>/sessions"
    }
    assert _urls_for(PreviewArchivedSessionsClearApi) == {"/agent/<uuid:agent_id>/preview/archived-sessions:clear"}


def test_session_id_routes_accept_opaque_non_uuid() -> None:
    """P3-10: session_id 是不透明字符串,路由必须是 <string:...> 而非 <uuid:...>。

    否则非 uuid 的 session_id 会在路由层 404,根本到不了 service 层;改成
    ``<string:session_id>`` 后任意字符串都能落下去,由 service 判 ``session_not_found``。
    """
    session_id_resources = {
        PreviewSessionManageApi,
        PreviewSessionArchiveApi,
        PreviewSessionUnarchiveApi,
        PreviewSessionMarkReadApi,
        PreviewSessionMarkUnreadApi,
        PreviewSessionGroupApi,
        PreviewSessionNewGroupApi,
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
        next_cursor="opaque",
        has_more=False,
        counts=AgentSessionCounts(active_count=1, ungrouped_count=1, archived_count=0),
    )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/catalog?status=archived&group_id={GROUP_ID}&unread=1&limit=10&cursor=c"
    ):
        body, status = unwrap(PreviewSessionCatalogApi.get)(
            PreviewSessionCatalogApi(), current_user=_user(), agent_id=AGENT_ID
        )

    assert status == 200
    assert body["items"][0]["id"] == SESSION_ID
    assert body["next_cursor"] == "opaque"
    assert body["counts"]["active_count"] == 1
    runtime_request, kwargs = service.list_catalog.call_args.args[0], service.list_catalog.call_args.kwargs
    assert runtime_request.role.value == "preview"
    assert kwargs == {
        "status": AgentSessionStatus.ARCHIVED,
        "query": None,
        "group_filter": "group",
        "group_id": GROUP_ID,
        "unread": True,
        "limit": 10,
        "cursor": "c",
    }


def test_catalog_maps_ungrouped_group_id(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.list_catalog.return_value = AgentSessionPage(
        items=[], counts=AgentSessionCounts(active_count=0, ungrouped_count=0, archived_count=0)
    )

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/sessions/catalog?group_id=ungrouped"):
        unwrap(PreviewSessionCatalogApi.get)(PreviewSessionCatalogApi(), current_user=_user(), agent_id=AGENT_ID)

    assert service.list_catalog.call_args.kwargs["group_filter"] == "ungrouped"
    assert service.list_catalog.call_args.kwargs["group_id"] is None


def test_rename_parses_if_match_and_calls_service(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_session.return_value = _summary()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}",
        method="PATCH",
        json={"title": "new title"},
        headers={"If-Match": "3"},
    ):
        body, status = unwrap(PreviewSessionManageApi.patch)(
            PreviewSessionManageApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    assert status == 200
    assert body["title"] == "hello"
    runtime_request, session_id, title, revision = service.rename_session.call_args.args
    assert runtime_request.role.value == "preview"
    assert session_id == SESSION_ID
    assert title == "new title"
    assert revision == 3


def test_delete_returns_204(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}",
        method="DELETE",
        headers={"If-Match": "3"},
    ):
        body, status = unwrap(PreviewSessionManageApi.delete)(
            PreviewSessionManageApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    assert (body, status) == ("", 204)
    assert service.delete_session.call_args.args[2] == 3


def test_group_post_removes_when_group_id_absent(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.remove_from_group.return_value = _summary()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/group",
        method="POST",
        json={"group_id": None},
        headers={"If-Match": "3"},
    ):
        unwrap(PreviewSessionGroupApi.post)(
            PreviewSessionGroupApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    service.remove_from_group.assert_called_once()
    service.add_to_group.assert_not_called()


def test_group_post_adds_when_group_id_present(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.add_to_group.return_value = _summary()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/group",
        method="POST",
        json={"group_id": GROUP_ID},
        headers={"If-Match": "3"},
    ):
        unwrap(PreviewSessionGroupApi.post)(
            PreviewSessionGroupApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    assert service.add_to_group.call_args.args[2] == GROUP_ID
    service.remove_from_group.assert_not_called()


def test_new_group_from_session(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.new_group_from_session.return_value = NewGroupFromSessionResult(
        group=_group(), session=_summary()
    )

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}/new-group",
        method="POST",
        json={"name": "releases"},
        headers={"If-Match": "3"},
    ):
        body, status = unwrap(PreviewSessionNewGroupApi.post)(
            PreviewSessionNewGroupApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
        )

    assert status == 200
    assert body["group"]["id"] == GROUP_ID
    assert service.new_group_from_session.call_args.args[2] == "releases"


def test_groups_create_and_list(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create_group.return_value = _group()
    service.list_groups.return_value = type(
        "GroupList", (), {"items": [_group()], "counts": AgentSessionCounts()}
    )()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/session-groups", method="POST", json={"name": "releases"}
    ):
        body, status = unwrap(PreviewSessionGroupsApi.post)(
            PreviewSessionGroupsApi(), current_user=_user(), agent_id=AGENT_ID
        )
    assert status == 201
    assert body["id"] == GROUP_ID
    assert service.create_group.call_args.args[1] == "releases"

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/session-groups", method="GET"):
        body, status = unwrap(PreviewSessionGroupsApi.get)(
            PreviewSessionGroupsApi(), current_user=_user(), agent_id=AGENT_ID
        )
    assert status == 200
    assert body["items"][0]["id"] == GROUP_ID


def test_group_item_rename_and_delete(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_group.return_value = _group()

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/session-groups/{GROUP_ID}",
        method="PATCH",
        json={"name": "new name"},
        headers={"If-Match": "7"},
    ):
        body, status = unwrap(PreviewSessionGroupItemApi.patch)(
            PreviewSessionGroupItemApi(), current_user=_user(), agent_id=AGENT_ID, group_id=GROUP_ID
        )
    assert status == 200
    assert service.rename_group.call_args.args[2] == "new name"
    assert service.rename_group.call_args.args[3] == 7

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/session-groups/{GROUP_ID}",
        method="DELETE",
        headers={"If-Match": "7"},
    ):
        body, status = unwrap(PreviewSessionGroupItemApi.delete)(
            PreviewSessionGroupItemApi(), current_user=_user(), agent_id=AGENT_ID, group_id=GROUP_ID
        )
    assert (body, status) == ("", 204)


def test_group_scoped_draft_create(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.create_in_group.return_value = SESSION_ID

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/session-groups/{GROUP_ID}/sessions", method="POST"
    ):
        body, status = unwrap(PreviewSessionGroupSessionsApi.post)(
            PreviewSessionGroupSessionsApi(), current_user=_user(), agent_id=AGENT_ID, group_id=GROUP_ID
        )

    assert (body, status) == ({"session_id": SESSION_ID}, 201)
    assert service.create_in_group.call_args.args[1] == GROUP_ID


def test_clear_archived(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.clear_archived.return_value = ClearArchivedResult(deleted=3, skipped_running=1)

    with app.test_request_context(f"/agent/{AGENT_ID}/preview/archived-sessions:clear", method="POST"):
        body, status = unwrap(PreviewArchivedSessionsClearApi.post)(
            PreviewArchivedSessionsClearApi(), current_user=_user(), agent_id=AGENT_ID
        )

    assert (body, status) == ({"deleted": 3, "skipped_running": 1}, 200)


def test_management_fault_maps_to_http_error(app: Flask, monkeypatch) -> None:
    service = _service(monkeypatch)
    service.rename_session.side_effect = SessionVersionConflict("stale")

    with app.test_request_context(
        f"/agent/{AGENT_ID}/preview/sessions/{SESSION_ID}",
        method="PATCH",
        json={"title": "x"},
        headers={"If-Match": "2"},
    ):
        with pytest.raises(SessionManagementHTTPError) as caught:
            unwrap(PreviewSessionManageApi.patch)(
                PreviewSessionManageApi(), current_user=_user(), agent_id=AGENT_ID, session_id=SESSION_ID
            )

    assert caught.value.code == 409
    assert caught.value.error_code == "session_version_conflict"

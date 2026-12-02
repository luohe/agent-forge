"""Use-case tests for AgentSessionManagementFacade (Catalog + Group + delete).

The repository ports are fakes so the business state machine is exercised in
isolation: lifecycle gates, revision CAS conflicts, delete orchestration and the
read-only ``run_status`` overlay. SQL-level semantics are covered separately in
the SQLAlchemy adapter tests.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import Mock

import pytest

from core.agent_sdk.application.session_management.contracts import (
    AgentSessionCounts,
    AgentSessionGroup,
    AgentSessionStatus,
    AgentSessionSummary,
    RunStatus,
    SessionCursor,
    SessionScope,
    encode_session_cursor,
)
from core.agent_sdk.application.session_management.errors import (
    ArchivedClearIncomplete,
    InvalidSessionCursor,
    InvalidSessionTitle,
    RuntimeUnavailable,
    SessionArchived,
    SessionBusy,
    SessionDeleteFailed,
    SessionDeletePending,
    SessionGroupNotFound,
    SessionGroupVersionConflict,
    SessionNotArchived,
    SessionNotFound,
    SessionVersionConflict,
)
from core.agent_sdk.application.session_management.facade import AgentSessionManagementFacade
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRole

_T0 = datetime(2026, 11, 15, 10, 0, 0)


def _scope() -> SessionScope:
    return SessionScope(tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW)


def _principal() -> RuntimePrincipal:
    return RuntimePrincipal(tenant_id="tenant-1", actor_type="account", actor_id="account-1")


def _summary(
    session_id: str = "session-1",
    *,
    status: AgentSessionStatus = AgentSessionStatus.ACTIVE,
    revision: int = 1,
    group_id: str | None = None,
    unread: bool = False,
    last_activity_at: datetime = _T0,
) -> AgentSessionSummary:
    return AgentSessionSummary(
        id=session_id,
        title="未命名会话",
        status=status,
        group_id=group_id,
        unread=unread,
        revision=revision,
        last_activity_at=last_activity_at,
        created_at=_T0,
        updated_at=_T0,
    )


def _group(
    group_id: str = "group-1",
    *,
    revision: int = 1,
    name: str = "Work",
    session_count: int = 0,
) -> AgentSessionGroup:
    return AgentSessionGroup(
        id=group_id,
        name=name,
        revision=revision,
        session_count=session_count,
        created_at=_T0,
        updated_at=_T0,
    )


class _FakeNodeDeletePort:
    """Node delete port whose verdicts are pre-scripted per session id."""

    def __init__(self) -> None:
        self.verdicts: dict[str, str] = {}
        self.many: dict[str, list[str]] = {"deleted": [], "busy": []}

    def delete(self, _scope, session_id: str) -> str:
        return self.verdicts.get(session_id, "deleted")

    def delete_many(self, _scope, session_ids: list[str]):
        from core.agent_sdk.application.session_management.contracts import DeleteManyResult

        deleted = [s for s in session_ids if s in self.many["deleted"]]
        busy = [s for s in session_ids if s in self.many["busy"]]
        return DeleteManyResult(deleted=deleted, busy=busy)


def _facade(*, catalog: Mock | None = None, groups: Mock | None = None, delete_node=None, run_status=None):
    catalog = catalog or Mock()
    groups = groups or Mock()
    facade = AgentSessionManagementFacade(
        catalog=catalog,
        groups=groups,
        delete_node=delete_node,
        run_status=run_status,
        clock=lambda: _T0,
        cursor_secret=None,
    )
    return facade, catalog, groups


# ------------------------------------------------------------------- create


def test_create_session_returns_uuid_without_catalog_write():
    facade, catalog, _ = _facade()
    session_id = facade.create_session()
    assert session_id
    catalog.ensure_first_message.assert_not_called()


def test_create_session_in_group_requires_existing_group():
    facade, _, groups = _facade()
    groups.get.return_value = None
    with pytest.raises(SessionGroupNotFound):
        facade.create_session_in_group(_scope(), "group-1")


# ------------------------------------------------------------ send boundary


def test_ensure_session_for_send_inserts_row():
    facade, catalog, _ = _facade()
    row = _summary()
    catalog.ensure_first_message.return_value = row

    assert facade.ensure_session_for_send(_scope(), _principal(), "session-1") is row


def test_ensure_session_for_send_validates_group():
    facade, _, groups = _facade()
    groups.get.return_value = None
    with pytest.raises(SessionGroupNotFound):
        facade.ensure_session_for_send(_scope(), _principal(), "session-1", group_id="group-1")


def test_ensure_session_for_send_derives_auto_title_from_first_message():
    facade, catalog, _ = _facade()
    catalog.ensure_first_message.return_value = _summary()

    facade.ensure_session_for_send(
        _scope(), _principal(), "session-1", first_message_text="  帮我写一个 PRD  "
    )

    assert catalog.ensure_first_message.call_args.kwargs["auto_title"] == "帮我写一个 PRD"


def test_ensure_session_for_send_empty_text_yields_no_auto_title():
    facade, catalog, _ = _facade()
    catalog.ensure_first_message.return_value = _summary()

    facade.ensure_session_for_send(_scope(), _principal(), "session-1", first_message_text="   ")

    assert catalog.ensure_first_message.call_args.kwargs["auto_title"] is None


def test_ensure_session_for_send_rejects_deleting():
    facade, catalog, _ = _facade()
    catalog.ensure_first_message.return_value = _summary(status=AgentSessionStatus.DELETING)
    with pytest.raises(SessionDeletePending):
        facade.ensure_session_for_send(_scope(), _principal(), "session-1")


# -------------------------------------------------------------------- read


def test_get_session_overlays_run_status():
    run_status = Mock()
    run_status.run_statuses.return_value = {"session-1": RunStatus.RUNNING}
    facade, catalog, _ = _facade(run_status=run_status)
    catalog.get.return_value = _summary()

    result = facade.get_session(_scope(), "session-1")

    assert result.run_status == RunStatus.RUNNING
    run_status.run_statuses.assert_called_once()


def test_get_session_runtime_unavailable_returns_unknown_status():
    run_status = Mock()
    run_status.run_statuses.side_effect = RuntimeError("boom")
    facade, catalog, _ = _facade(run_status=run_status)
    catalog.get.return_value = _summary()

    assert facade.get_session(_scope(), "session-1").run_status == RunStatus.UNKNOWN


def test_get_session_missing_raises():
    facade, catalog, _ = _facade()
    catalog.get.return_value = None
    with pytest.raises(SessionNotFound):
        facade.get_session(_scope(), "session-1")


def test_list_sessions_pagination_and_counts():
    facade, catalog, _ = _facade()
    catalog.list_page.return_value = [_summary("s2"), _summary("s1")]
    catalog.counts.return_value = AgentSessionCounts(ungrouped_count=2)

    page = facade.list_sessions(_scope(), limit=1)

    assert [item.id for item in page.items] == ["s2"]
    assert page.has_more is True
    assert page.next_cursor is not None
    assert page.counts.ungrouped_count == 2


def test_list_sessions_no_more_when_page_not_full():
    facade, catalog, _ = _facade()
    catalog.list_page.return_value = [_summary("s1")]
    catalog.counts.return_value = AgentSessionCounts(ungrouped_count=1)

    page = facade.list_sessions(_scope(), limit=5)

    assert page.has_more is False
    assert page.next_cursor is None


def test_list_sessions_rejects_mismatched_cursor():
    facade, catalog, _ = _facade()
    catalog.list_page.return_value = []

    cursor = SessionCursor(
        tenant_id="other-tenant",
        app_id="app-1",
        runtime_role=RuntimeRole.PREVIEW,
        lifecycle=AgentSessionStatus.ACTIVE,
        last_activity_at=_T0,
        id="session-1",
    )

    with pytest.raises(InvalidSessionCursor):
        facade.list_sessions(_scope(), cursor=encode_session_cursor(cursor))


# ------------------------------------------------------------ session edits


def test_rename_session_applies_title_and_revision():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary()
    catalog.update_cas.return_value = _summary(revision=2)

    result = facade.rename_session(_scope(), "session-1", "  新标题  ", 1, _principal())

    assert result.revision == 2
    catalog.update_cas.assert_called_once()


def test_rename_session_validates_title():
    facade, catalog, _ = _facade()
    with pytest.raises(InvalidSessionTitle):
        facade.rename_session(_scope(), "session-1", "   ", 1, _principal())
    catalog.update_cas.assert_not_called()


def test_rename_session_rejects_stale_revision():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary(revision=2)
    with pytest.raises(SessionVersionConflict):
        facade.rename_session(_scope(), "session-1", "标题", 1, _principal())


def test_rename_session_rejects_archived():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)
    with pytest.raises(SessionArchived):
        facade.rename_session(_scope(), "session-1", "标题", 1, _principal())


def test_archive_transitions_active_to_archived():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary()
    catalog.update_cas.return_value = _summary(status=AgentSessionStatus.ARCHIVED)

    result = facade.archive(_scope(), "session-1", 1, _principal())

    assert result.status == AgentSessionStatus.ARCHIVED
    changes = catalog.update_cas.call_args.kwargs["changes"]
    assert changes["lifecycle"] == AgentSessionStatus.ARCHIVED.value
    assert changes["group_id"] is None


def test_archive_is_idempotent_when_already_archived():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)

    result = facade.archive(_scope(), "session-1", 1, _principal())

    assert result.status == AgentSessionStatus.ARCHIVED
    catalog.update_cas.assert_not_called()


def test_unarchive_transitions_archived_to_active():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)
    catalog.update_cas.return_value = _summary(status=AgentSessionStatus.ACTIVE)

    result = facade.unarchive(_scope(), "session-1", 1, _principal())

    assert result.status == AgentSessionStatus.ACTIVE


def test_add_to_group_requires_active_and_existing_group():
    facade, catalog, groups = _facade()
    catalog.get.return_value = _summary()
    groups.get.return_value = _group()
    catalog.update_cas.return_value = _summary(group_id="group-1")

    result = facade.add_to_group(_scope(), "session-1", "group-1", 1, _principal())

    assert result.group_id == "group-1"
    assert catalog.update_cas.call_args.kwargs["changes"] == {"group_id": "group-1"}


def test_add_to_group_missing_group_raises():
    facade, catalog, groups = _facade()
    catalog.get.return_value = _summary()
    groups.get.return_value = None
    with pytest.raises(SessionGroupNotFound):
        facade.add_to_group(_scope(), "session-1", "group-1", 1, _principal())


def test_new_group_from_session_returns_atomic_result():
    facade, catalog, groups = _facade()
    catalog.get.return_value = _summary()
    group = _group()
    moved = _summary(revision=2, group_id="group-1")
    groups.create_group_and_move_session_cas.return_value = (group, moved)

    result = facade.new_group_from_session(_scope(), "session-1", "Work", 1, _principal())

    assert result.group.id == "group-1"
    assert result.session.group_id == "group-1"


def test_new_group_from_session_conflict_raises():
    facade, catalog, groups = _facade()
    catalog.get.return_value = _summary()
    groups.create_group_and_move_session_cas.return_value = None
    with pytest.raises(SessionVersionConflict):
        facade.new_group_from_session(_scope(), "session-1", "Work", 1, _principal())


# ------------------------------------------------------------------- delete


def test_delete_active_session_refused():
    facade, catalog, _ = _facade()
    catalog.get.return_value = _summary(status=AgentSessionStatus.ACTIVE)
    with pytest.raises(SessionNotArchived):
        facade.delete_session(_scope(), "session-1", 1, _principal())


def test_delete_session_busy_refused():
    node = _FakeNodeDeletePort()
    node.verdicts["session-1"] = "busy"
    facade, catalog, _ = _facade(delete_node=node)
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)
    with pytest.raises(SessionBusy):
        facade.delete_session(_scope(), "session-1", 1, _principal())
    catalog.delete_row.assert_not_called()


def test_delete_session_failed_marks_deleting_and_raises():
    node = _FakeNodeDeletePort()
    node.verdicts["session-1"] = "failed"
    facade, catalog, _ = _facade(delete_node=node)
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)
    catalog.transition_to_deleting_cas.return_value = _summary(status=AgentSessionStatus.DELETING)

    with pytest.raises(SessionDeleteFailed):
        facade.delete_session(_scope(), "session-1", 1, _principal())

    assert catalog.transition_to_deleting_cas.call_args.kwargs["last_error"]
    catalog.delete_row.assert_not_called()


def test_delete_session_archived_transitions_then_deletes_row():
    node = _FakeNodeDeletePort()
    facade, catalog, _ = _facade(delete_node=node)
    catalog.get.return_value = _summary(status=AgentSessionStatus.ARCHIVED)
    catalog.transition_to_deleting_cas.return_value = _summary(status=AgentSessionStatus.DELETING)

    facade.delete_session(_scope(), "session-1", 1, _principal())

    catalog.transition_to_deleting_cas.assert_called_once()
    catalog.delete_row.assert_called_once_with(_scope(), "session-1")


def test_delete_session_deleting_retry_skips_transition():
    node = _FakeNodeDeletePort()
    facade, catalog, _ = _facade(delete_node=node)
    catalog.get.return_value = _summary(status=AgentSessionStatus.DELETING)

    facade.delete_session(_scope(), "session-1", 1, _principal())

    catalog.transition_to_deleting_cas.assert_not_called()
    catalog.delete_row.assert_called_once_with(_scope(), "session-1")


def test_clear_archived_empty_short_circuits():
    facade, catalog, _ = _facade()
    catalog.list_archived.return_value = []

    result = facade.clear_archived(_scope(), _principal())

    assert result.deleted == 0
    assert result.skipped_running == 0


def test_clear_archived_restores_unconfirmed_and_fails():
    node = _FakeNodeDeletePort()
    node.many["deleted"] = ["s1"]
    node.many["busy"] = ["s2"]
    facade, catalog, _ = _facade(delete_node=node)
    catalog.list_archived.return_value = [_summary("s1"), _summary("s2"), _summary("s3")]
    catalog.delete_rows_deleting.return_value = 1

    with pytest.raises(ArchivedClearIncomplete):
        facade.clear_archived(_scope(), _principal())

    # Freeze-first: every archived row is frozen before the Node is asked to
    # delete transcripts. Confirmed ids are dropped; the rest go back to archived.
    assert catalog.transition_to_deleting_cas.call_count == 3
    catalog.delete_rows_deleting.assert_called_once_with(_scope(), ["s1"])
    catalog.restore_deleting_to_archived.assert_called_once()
    assert catalog.restore_deleting_to_archived.call_args.args[1] == ["s2", "s3"]


def test_clear_archived_all_confirmed_does_not_restore():
    node = _FakeNodeDeletePort()
    node.many["deleted"] = ["s1"]
    facade, catalog, _ = _facade(delete_node=node)
    catalog.list_archived.return_value = [_summary("s1")]
    catalog.delete_rows_deleting.return_value = 1

    result = facade.clear_archived(_scope(), _principal())

    assert result.deleted == 1
    assert result.skipped_running == 0
    catalog.restore_deleting_to_archived.assert_not_called()


def test_clear_archived_node_failure_restores_frozen_rows():
    node = _FakeNodeDeletePort()

    def _boom(_scope, _session_ids):
        raise RuntimeUnavailable("runtime node is unreachable")

    node.delete_many = _boom  # type: ignore[method-assign]
    facade, catalog, _ = _facade(delete_node=node)
    catalog.list_archived.return_value = [_summary("s1"), _summary("s2")]

    with pytest.raises(RuntimeUnavailable):
        facade.clear_archived(_scope(), _principal())

    catalog.delete_rows_deleting.assert_not_called()
    catalog.restore_deleting_to_archived.assert_called_once()
    assert catalog.restore_deleting_to_archived.call_args.args[1] == ["s1", "s2"]


# --------------------------------------------------------------- auto-archive


def test_auto_archive_expired_skips_cas_misses():
    facade, catalog, _ = _facade()
    catalog.list_expired_active.return_value = [_summary("s1"), _summary("s2")]
    catalog.archive_expired_cas.side_effect = [_summary(status=AgentSessionStatus.ARCHIVED), None]

    assert facade.auto_archive_expired(_scope(), cutoff=_T0) == 1

    # The guarded UPDATE re-checks the cutoff at write time, not just at SELECT.
    assert catalog.archive_expired_cas.call_args_list[0].kwargs["cutoff"] == _T0


# ------------------------------------------------------------------- groups


def test_create_group_returns_group():
    facade, _, groups = _facade()
    groups.create.return_value = _group()
    assert facade.create_group(_scope(), "Work", _principal()).id == "group-1"


def test_rename_group_conflict():
    facade, _, groups = _facade()
    groups.get.return_value = _group(revision=2)
    with pytest.raises(SessionGroupVersionConflict):
        facade.rename_group(_scope(), "group-1", "New", 1, _principal())


def test_rename_group_missing():
    facade, _, groups = _facade()
    groups.get.return_value = None
    with pytest.raises(SessionGroupNotFound):
        facade.rename_group(_scope(), "group-1", "New", 1, _principal())


def test_delete_group_conflict_on_cas_miss():
    facade, _, groups = _facade()
    groups.get.return_value = _group(revision=1)
    groups.delete_group_clearing_members_cas.return_value = False
    with pytest.raises(SessionGroupVersionConflict):
        facade.delete_group(_scope(), "group-1", 1)


def test_list_groups_bundles_counts():
    facade, catalog, groups = _facade()
    groups.list.return_value = [_group()]
    catalog.counts.return_value = AgentSessionCounts(ungrouped_count=3)

    result = facade.list_groups(_scope())

    assert len(result.items) == 1
    assert result.counts.ungrouped_count == 3

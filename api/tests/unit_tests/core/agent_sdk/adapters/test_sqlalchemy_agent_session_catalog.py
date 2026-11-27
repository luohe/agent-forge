"""SQLAlchemy adapter tests for the Session Catalog (real SQLite schema).

These exercise the SQL semantics the facade relies on: keyset pagination,
revision-CAS (rowcount is a reliable match signal because every CAS bumps
``revision``), first-message idempotency, GREATEST activity projection and
title projection.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import sessionmaker

from core.agent_sdk.adapters.sqlalchemy_agent_session_catalog import SQLAlchemyAgentSessionCatalog
from core.agent_sdk.application.session_management.contracts import (
    DEFAULT_SESSION_TITLE,
    AgentSessionStatus,
    GroupFilter,
    SessionScope,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRole

_T0 = datetime(2026, 11, 15, 10, 0, 0)


def _scope() -> SessionScope:
    return SessionScope(tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW)


def _principal() -> RuntimePrincipal:
    return RuntimePrincipal(tenant_id="tenant-1", actor_type="account", actor_id="account-1")


def _catalog(factory: sessionmaker) -> SQLAlchemyAgentSessionCatalog:
    return SQLAlchemyAgentSessionCatalog(factory, clock=lambda: _T0)


def _seed(
    catalog: SQLAlchemyAgentSessionCatalog,
    session_id: str,
    *,
    now: datetime | None = None,
    group_id: str | None = None,
    agent_id: str | None = None,
):
    return catalog.ensure_first_message(
        _scope(),
        session_id,
        principal=_principal(),
        group_id=group_id,
        agent_id=agent_id,
        now=now or _T0,
    )


def test_ensure_first_message_inserts_active_row(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)

    row = _seed(catalog, "session-1")

    assert row.id == "session-1"
    assert row.status == AgentSessionStatus.ACTIVE
    assert row.revision == 1
    assert row.title == DEFAULT_SESSION_TITLE
    assert row.group_id is None


def test_ensure_first_message_is_idempotent(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "session-1", now=_T0)

    again = _seed(catalog, "session-1", now=_T0 + timedelta(minutes=5))

    assert again.revision == 1
    # The second call must not double-insert or bump activity.
    assert catalog.get(_scope(), "session-1").last_activity_at == _T0


def test_get_missing_returns_none(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    assert catalog.get(_scope(), "does-not-exist") is None


def test_list_page_orders_desc_and_paginates(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0)
    _seed(catalog, "s2", now=_T0 + timedelta(minutes=1))
    _seed(catalog, "s3", now=_T0 + timedelta(minutes=2))

    # The adapter returns limit + 1 rows so the facade can detect has_more.
    page = catalog.list_page(_scope(), lifecycle="active", limit=2)

    assert [s.id for s in page] == ["s3", "s2", "s1"]


def test_list_page_keyset_boundary_excludes_newer_rows(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0)
    _seed(catalog, "s2", now=_T0 + timedelta(minutes=1))
    _seed(catalog, "s3", now=_T0 + timedelta(minutes=2))

    boundary = catalog.get(_scope(), "s2")
    page = catalog.list_page(
        _scope(),
        lifecycle="active",
        limit=10,
        after_activity=boundary.last_activity_at,
        after_id=boundary.id,
    )

    assert [s.id for s in page] == ["s1"]


def test_list_page_filters_by_group_and_unread(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", group_id="group-1")
    _seed(catalog, "s2")
    catalog.update_cas(_scope(), "s2", 1, principal=_principal(), now=_T0, changes={"unread": True})

    grouped = catalog.list_page(
        _scope(), lifecycle="active", limit=10, group_filter=GroupFilter.GROUP, group_id="group-1"
    )
    ungrouped = catalog.list_page(_scope(), lifecycle="active", limit=10, group_filter=GroupFilter.UNGROUPED)
    unread_only = catalog.list_page(_scope(), lifecycle="active", limit=10, unread=True)

    assert [s.id for s in grouped] == ["s1"]
    assert [s.id for s in ungrouped] == ["s2"]
    assert [s.id for s in unread_only] == ["s2"]


def test_list_page_title_substring_search_is_normalized(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    catalog.update_cas(
        _scope(),
        "s1",
        1,
        principal=_principal(),
        now=_T0,
        changes={
            "custom_title": "Hello World",
            "effective_title": "Hello World",
            "normalized_effective_title": "hello world",
        },
    )

    assert [s.id for s in catalog.list_page(_scope(), lifecycle="active", limit=10, query="world")] == ["s1"]


def test_counts_report_ungrouped_and_archived_partitions(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", group_id="group-1")
    _seed(catalog, "s2")
    _seed(catalog, "s3")
    catalog.update_cas(_scope(), "s3", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})

    counts = catalog.counts(_scope())

    assert counts.ungrouped_count == 1
    assert counts.archived_count == 1


def test_update_cas_applies_changes_and_bumps_revision(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")

    updated = catalog.update_cas(
        _scope(),
        "s1",
        1,
        principal=_principal(),
        now=_T0,
        changes={
            "custom_title": "我的标题",
            "effective_title": "我的标题",
            "normalized_effective_title": "我的标题",
        },
    )

    assert updated.revision == 2
    assert updated.title == "我的标题"


def test_update_cas_conflict_returns_none_and_persists_nothing(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")

    assert (
        catalog.update_cas(_scope(), "s1", 99, principal=_principal(), now=_T0, changes={"custom_title": "x"}) is None
    )
    assert catalog.get(_scope(), "s1").revision == 1
    assert catalog.get(_scope(), "s1").title == DEFAULT_SESSION_TITLE


def test_transition_to_deleting_requires_archived(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")

    # Active rows must not transition to deleting.
    assert catalog.transition_to_deleting_cas(_scope(), "s1", 1, principal=_principal(), started_at=_T0) is None

    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})
    deleting = catalog.transition_to_deleting_cas(_scope(), "s1", 2, principal=_principal(), started_at=_T0)

    assert deleting.status == AgentSessionStatus.DELETING


def test_delete_row_removes_session(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    catalog.delete_row(_scope(), "s1")
    assert catalog.get(_scope(), "s1") is None


def test_delete_rows_deleting_deletes_only_deleting_matches(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    _seed(catalog, "s2")
    # Freeze s1 into deleting (archive first, then transition), leave s2 active.
    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})
    catalog.transition_to_deleting_cas(_scope(), "s1", 2, principal=_principal(), started_at=_T0)

    deleted = catalog.delete_rows_deleting(_scope(), ["s1", "s2"])

    assert deleted == 1
    assert catalog.get(_scope(), "s1") is None
    assert catalog.get(_scope(), "s2") is not None


def test_restore_deleting_to_archived_only_moves_deleting_rows(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    _seed(catalog, "s2")
    _seed(catalog, "s3")
    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})
    catalog.transition_to_deleting_cas(_scope(), "s1", 2, principal=_principal(), started_at=_T0)
    catalog.update_cas(_scope(), "s2", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})
    catalog.transition_to_deleting_cas(_scope(), "s2", 2, principal=_principal(), started_at=_T0)

    restored = catalog.restore_deleting_to_archived(_scope(), ["s1", "s3"], now=_T0)

    assert restored == 1
    assert catalog.get(_scope(), "s1").status == AgentSessionStatus.ARCHIVED
    assert catalog.get(_scope(), "s2").status == AgentSessionStatus.DELETING
    assert catalog.get(_scope(), "s3").status == AgentSessionStatus.ACTIVE


def test_delete_rows_deleting_empty_ids_is_noop(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    assert catalog.delete_rows_deleting(_scope(), []) == 0


def test_ensure_first_message_writes_auto_title(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)

    row = catalog.ensure_first_message(
        _scope(),
        "session-1",
        principal=_principal(),
        group_id=None,
        agent_id=None,
        auto_title="帮我写一个 PRD",
        now=_T0,
    )

    assert row.title == "帮我写一个 PRD"


def test_archive_expired_cas_archives_only_if_still_idle(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0 - timedelta(minutes=10))
    cutoff = _T0 - timedelta(minutes=5)

    archived = catalog.archive_expired_cas(_scope(), "s1", 1, cutoff=cutoff, now=_T0)

    assert archived.status == AgentSessionStatus.ARCHIVED
    assert archived.auto_archived is True
    assert archived.group_id is None


def test_archive_expired_cas_misses_when_activity_advanced(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0 - timedelta(minutes=10))
    cutoff = _T0 - timedelta(minutes=5)
    # A message landed after the candidate SELECT, moving last_activity_at past cutoff.
    catalog.bump_activity(_scope(), "s1", event_time=_T0)

    assert catalog.archive_expired_cas(_scope(), "s1", 1, cutoff=cutoff, now=_T0) is None
    assert catalog.get(_scope(), "s1").status == AgentSessionStatus.ACTIVE


def test_archive_expired_cas_misses_on_revision_conflict(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0 - timedelta(minutes=10))
    cutoff = _T0 - timedelta(minutes=5)

    assert catalog.archive_expired_cas(_scope(), "s1", 99, cutoff=cutoff, now=_T0) is None


def test_bump_activity_advances_only_forward_and_projects_auto_title(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0)

    # An older event must not move last_activity_at backward.
    catalog.bump_activity(_scope(), "s1", event_time=_T0 - timedelta(minutes=5), auto_title="old")
    assert catalog.get(_scope(), "s1").last_activity_at == _T0

    catalog.bump_activity(_scope(), "s1", event_time=_T0 + timedelta(minutes=1), auto_title="新自动标题")
    row = catalog.get(_scope(), "s1")
    assert row.last_activity_at == _T0 + timedelta(minutes=1)
    assert row.title == "新自动标题"


def test_bump_activity_does_not_overwrite_custom_title(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    catalog.update_cas(
        _scope(), "s1", 1, principal=_principal(), now=_T0,
        changes={"custom_title": "我的标题", "effective_title": "我的标题", "normalized_effective_title": "我的标题"},
    )

    catalog.bump_activity(_scope(), "s1", event_time=_T0 + timedelta(minutes=1), auto_title="新的自动标题")

    assert catalog.get(_scope(), "s1").title == "我的标题"


def test_bump_activity_never_touches_archived_rows(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0 - timedelta(minutes=10))
    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})

    assert catalog.bump_activity(_scope(), "s1", event_time=_T0, auto_title="new") is None
    assert catalog.get(_scope(), "s1").status == AgentSessionStatus.ARCHIVED


def test_sync_auto_title_updates_title_without_moving_activity(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0)

    catalog.sync_auto_title(_scope(), "s1", "SDK summary")

    row = catalog.get(_scope(), "s1")
    assert row.title == "SDK summary"
    assert row.last_activity_at == _T0


def test_sync_auto_title_does_not_overwrite_custom_title(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    catalog.update_cas(
        _scope(), "s1", 1, principal=_principal(), now=_T0,
        changes={"custom_title": "我的标题", "effective_title": "我的标题", "normalized_effective_title": "我的标题"},
    )

    catalog.sync_auto_title(_scope(), "s1", "SDK summary")

    assert catalog.get(_scope(), "s1").title == "我的标题"


def test_sync_auto_title_is_idempotent(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")

    first = catalog.sync_auto_title(_scope(), "s1", "SDK summary")
    second = catalog.sync_auto_title(_scope(), "s1", "SDK summary")

    assert first is not None
    assert second is None
    assert catalog.get(_scope(), "s1").title == "SDK summary"


def test_sync_auto_title_never_touches_archived_rows(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0 - timedelta(minutes=10))
    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})

    assert catalog.sync_auto_title(_scope(), "s1", "new") is None


def test_mark_unread_flips_unread_without_bumping_revision(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")

    updated = catalog.mark_unread(_scope(), "s1", now=_T0)

    assert updated.unread is True
    # Server-initiated, no CAS: revision must not move.
    assert updated.revision == 1


def test_mark_unread_ignores_archived_rows(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1")
    catalog.update_cas(_scope(), "s1", 1, principal=_principal(), now=_T0, changes={"lifecycle": "archived"})

    assert catalog.mark_unread(_scope(), "s1", now=_T0) is None
    assert catalog.get(_scope(), "s1").unread is False


def test_mark_unread_missing_row_returns_none(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    assert catalog.mark_unread(_scope(), "does-not-exist", now=_T0) is None


def test_list_expired_active_returns_oldest_first(sqlite_session_factory):
    catalog = _catalog(sqlite_session_factory)
    _seed(catalog, "s1", now=_T0)
    _seed(catalog, "s2", now=_T0 + timedelta(minutes=10))

    expired = catalog.list_expired_active(_scope(), cutoff=_T0 + timedelta(minutes=5), limit=10)

    assert [s.id for s in expired] == ["s1"]

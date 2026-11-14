"""SQLAlchemy adapter tests for the Session Group repository (real SQLite).

Focus on the two atomic multi-row operations (delete group -> members fall into
Ungrouped; new group from session -> create + move in one commit) and the
normalized-name uniqueness that backs conflict reporting.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy.orm import sessionmaker

from core.agent_sdk.adapters.sqlalchemy_agent_session_catalog import SQLAlchemyAgentSessionCatalog
from core.agent_sdk.adapters.sqlalchemy_agent_session_groups import SQLAlchemyAgentSessionGroups
from core.agent_sdk.application.session_management.contracts import SessionScope
from core.agent_sdk.application.session_management.errors import SessionGroupNameConflict
from core.agent_sdk.application.session_runtime.contracts import RuntimePrincipal, RuntimeRole

_T0 = datetime(2026, 11, 15, 10, 0, 0)


def _scope() -> SessionScope:
    return SessionScope(tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW)


def _principal() -> RuntimePrincipal:
    return RuntimePrincipal(tenant_id="tenant-1", actor_type="account", actor_id="account-1")


def _catalog(factory: sessionmaker) -> SQLAlchemyAgentSessionCatalog:
    return SQLAlchemyAgentSessionCatalog(factory, clock=lambda: _T0)


def _groups(factory: sessionmaker) -> SQLAlchemyAgentSessionGroups:
    return SQLAlchemyAgentSessionGroups(factory, clock=lambda: _T0)


def test_create_and_get_group(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)

    assert group.id
    assert group.revision == 1
    assert group.session_count == 0
    assert groups.get(_scope(), group.id).name == "Work"


def test_create_group_conflicts_on_normalized_name(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    groups.create(_scope(), "Work", principal=_principal(), now=_T0)

    # Same normalized name (case-folded) must conflict.
    with pytest.raises(SessionGroupNameConflict):
        groups.create(_scope(), "work", principal=_principal(), now=_T0)


def test_list_returns_groups_with_active_counts(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    catalog = _catalog(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)
    catalog.ensure_first_message(_scope(), "s1", principal=_principal(), group_id=group.id, now=_T0)
    catalog.ensure_first_message(_scope(), "s2", principal=_principal(), group_id=None, now=_T0)

    listed = groups.list(_scope())

    assert len(listed) == 1
    assert listed[0].session_count == 1


def test_rename_cas_applies_and_returns_counts(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)

    renamed = groups.rename_cas(_scope(), group.id, 1, "Travel", principal=_principal(), now=_T0)

    assert renamed.name == "Travel"
    assert renamed.revision == 2


def test_rename_cas_conflict_returns_none(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)

    assert groups.rename_cas(_scope(), group.id, 99, "Travel", principal=_principal(), now=_T0) is None


def test_delete_group_clears_members_and_removes_row(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    catalog = _catalog(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)
    catalog.ensure_first_message(_scope(), "s1", principal=_principal(), group_id=group.id, now=_T0)

    assert groups.delete_group_clearing_members_cas(_scope(), group.id, 1, now=_T0) is True

    assert groups.get(_scope(), group.id) is None
    member = catalog.get(_scope(), "s1")
    assert member.group_id is None  # fell into Ungrouped


def test_delete_group_cas_miss_rolls_back_member_clear(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    catalog = _catalog(sqlite_session_factory)
    group = groups.create(_scope(), "Work", principal=_principal(), now=_T0)
    catalog.ensure_first_message(_scope(), "s1", principal=_principal(), group_id=group.id, now=_T0)

    assert groups.delete_group_clearing_members_cas(_scope(), group.id, 99, now=_T0) is False

    # Atomic rollback: the group still exists and the member is still grouped.
    assert groups.get(_scope(), group.id) is not None
    assert catalog.get(_scope(), "s1").group_id == group.id


def test_new_group_from_session_creates_group_and_moves_session_atomically(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    catalog = _catalog(sqlite_session_factory)
    catalog.ensure_first_message(_scope(), "s1", principal=_principal(), group_id=None, now=_T0)

    result = groups.create_group_and_move_session_cas(
        _scope(), "s1", expected_revision=1, name="Work", principal=_principal(), now=_T0
    )

    assert result is not None
    group, session = result
    assert group.session_count == 1
    assert session.group_id == group.id
    assert session.revision == 2


def test_new_group_from_session_cas_miss_rolls_back_group(sqlite_session_factory):
    groups = _groups(sqlite_session_factory)
    catalog = _catalog(sqlite_session_factory)
    catalog.ensure_first_message(_scope(), "s1", principal=_principal(), group_id=None, now=_T0)

    result = groups.create_group_and_move_session_cas(
        _scope(), "s1", expected_revision=99, name="Work", principal=_principal(), now=_T0
    )

    assert result is None
    # The group created inside the transaction must be rolled back.
    assert groups.list(_scope()) == []
    assert catalog.get(_scope(), "s1").group_id is None

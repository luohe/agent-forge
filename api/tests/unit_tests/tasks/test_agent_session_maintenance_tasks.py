"""Scheduler maintenance pass semantics (auto-archive + deleting-retry)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from core.agent_sdk.application.session_management.errors import SessionBusy
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from libs.datetime_utils import naive_utc_now
from tasks.agent_session_maintenance_tasks import (
    auto_archive_expired_sessions,
    retry_deleting_sessions,
)


class _FakeSession:
    def __init__(self, *, scope_rows=None, deleting_rows=None) -> None:
        self._scope_rows = scope_rows or []
        self._deleting_rows = deleting_rows or []

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def execute(self, _stmt):
        result = Mock()
        result.all.return_value = self._scope_rows
        return result

    def scalars(self, _stmt):
        result = Mock()
        result.all.return_value = self._deleting_rows
        return result


def _patch_session_factory(monkeypatch, *, scope_rows=None, deleting_rows=None) -> _FakeSession:
    fake = _FakeSession(scope_rows=scope_rows, deleting_rows=deleting_rows)
    factory = Mock()
    factory.create_session.return_value = fake
    monkeypatch.setattr("tasks.agent_session_maintenance_tasks.session_factory", factory)
    return fake


def _patch_facade(monkeypatch) -> Mock:
    facade = Mock()
    builder = Mock(return_value=facade)
    monkeypatch.setattr(
        "services.agent_session_management_composition.build_agent_session_management_facade",
        builder,
    )
    facade._builder = builder
    return facade


def test_auto_archive_enumerates_scopes_and_sums(monkeypatch) -> None:
    monkeypatch.setattr("tasks.agent_session_maintenance_tasks.dify_config.AGENT_SESSION_AUTO_ARCHIVE_IDLE_DAYS", 14)
    monkeypatch.setattr("tasks.agent_session_maintenance_tasks.dify_config.AGENT_SESSION_AUTO_ARCHIVE_BATCH_SIZE", 100)

    scope_rows = [
        ("tenant-1", "app-1", RuntimeRole.PREVIEW),
        ("tenant-2", "app-2", RuntimeRole.PUBLISHED),
    ]
    _patch_session_factory(monkeypatch, scope_rows=scope_rows)
    facade = _patch_facade(monkeypatch)
    facade.auto_archive_expired.side_effect = [3, 5]

    total = auto_archive_expired_sessions()

    assert total == 8
    assert facade.auto_archive_expired.call_count == 2

    first_call = facade.auto_archive_expired.call_args_list[0]
    first_scope, first_kwargs = first_call.args[0], first_call.kwargs
    assert (first_scope.tenant_id, first_scope.app_id, first_scope.runtime_role) == (
        "tenant-1",
        "app-1",
        RuntimeRole.PREVIEW,
    )
    # cutoff is ~14 days before now, and the batch size is passed through.
    expected_cutoff = naive_utc_now() - timedelta(days=14)
    assert abs((first_kwargs["cutoff"] - expected_cutoff).total_seconds()) < 5
    assert first_kwargs["limit"] == 100


def test_auto_archive_no_candidates_skips_facade_work(monkeypatch) -> None:
    _patch_session_factory(monkeypatch, scope_rows=[])
    facade = _patch_facade(monkeypatch)

    assert auto_archive_expired_sessions() == 0
    facade.auto_archive_expired.assert_not_called()


def test_retry_deleting_deletes_rows_and_counts(monkeypatch) -> None:
    rows = [
        SimpleNamespace(
            id="sess-1",
            tenant_id="tenant-1",
            app_id="app-1",
            runtime_role=RuntimeRole.PREVIEW,
            revision=3,
        ),
        SimpleNamespace(
            id="sess-2",
            tenant_id="tenant-2",
            app_id="app-2",
            runtime_role=RuntimeRole.PUBLISHED,
            revision=9,
        ),
    ]
    _patch_session_factory(monkeypatch, deleting_rows=rows)
    facade = _patch_facade(monkeypatch)
    node_port = Mock()
    monkeypatch.setattr(
        "services.agent_runtime_composition.build_node_delete_port", Mock(return_value=node_port)
    )

    deleted = retry_deleting_sessions()

    assert deleted == 2
    assert facade.delete_session.call_count == 2

    # The facade is built with the Node delete port (physical delete path).
    assert facade._builder.call_args.kwargs == {"delete_node": node_port}

    # First retry carries the synthetic service principal.
    scope, session_id, revision, principal = facade.delete_session.call_args_list[0].args
    assert (scope.tenant_id, session_id, revision) == ("tenant-1", "sess-1", 3)
    assert principal.actor_type == "service_end_user"
    assert principal.actor_id == "system"
    assert principal.tenant_id == "tenant-1"


def test_retry_deleting_skips_failed_rows(monkeypatch) -> None:
    rows = [
        SimpleNamespace(
            id="sess-1", tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW, revision=3
        ),
        SimpleNamespace(
            id="sess-2", tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW, revision=4
        ),
    ]
    _patch_session_factory(monkeypatch, deleting_rows=rows)
    facade = _patch_facade(monkeypatch)
    facade.delete_session.side_effect = [None, SessionBusy("busy")]
    monkeypatch.setattr("services.agent_runtime_composition.build_node_delete_port", Mock())

    assert retry_deleting_sessions() == 1


def test_retry_deleting_no_rows_returns_zero_without_facade(monkeypatch) -> None:
    _patch_session_factory(monkeypatch, deleting_rows=[])
    facade_builder = Mock()
    monkeypatch.setattr(
        "services.agent_session_management_composition.build_agent_session_management_facade",
        facade_builder,
    )

    assert retry_deleting_sessions() == 0
    facade_builder.assert_not_called()

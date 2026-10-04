from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from models.enums import AppTriggerStatus, AppTriggerType
from services.trigger.app_trigger_service import AppTriggerService

_SVC_PATH = "services.trigger.app_trigger_service"


def _trigger_row(**overrides) -> SimpleNamespace:
    """Return a mock AppTrigger row carrying the fields the service reads."""
    fields = {
        "id": "trigger-1",
        "tenant_id": "tenant-1",
        "app_id": "app-1",
        "trigger_type": AppTriggerType.WEBHOOK.value,
        "title": "webhook-1",
        "source_id": "webhook-1",
        "provider_name": "",
        "status": AppTriggerStatus.ENABLED.value,
        "created_at": None,
        "updated_at": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


@contextmanager
def _session(mock_session: MagicMock):
    """Route the service's ``sessionmaker(bind=db.engine)`` to ``mock_session``.

    The service opens sessions two ways: ``sessionmaker(...)`` then ``()`` (list/get)
    or ``sessionmaker(...)`` then ``.begin()`` inside a ``with`` (update/delete/mark).
    All four paths funnel to ``mock_session`` so assertions land on a single object.

    ``db`` is replaced wholesale (rather than patching ``db.engine``) because
    ``db.engine`` is a dynamic flask-sqlalchemy property whose read requires an app
    context, so ``patch.object(db, "engine")`` fails before it can take effect.
    """
    mock_session.return_value = mock_session
    mock_session.begin.return_value = mock_session
    mock_session.__enter__.return_value = mock_session
    mock_session.__exit__.return_value = None
    fake_db = SimpleNamespace(engine=MagicMock())
    with (
        patch(f"{_SVC_PATH}.db", new=fake_db),
        patch(f"{_SVC_PATH}.sessionmaker", new=MagicMock(return_value=mock_session)),
    ):
        yield mock_session


class TestListAndGet:
    def test_list_triggers_scopes_to_tenant_and_app(self):
        session = MagicMock()
        session.scalars.return_value.all.return_value = [_trigger_row(), _trigger_row(id="trigger-2")]

        with _session(session):
            result = AppTriggerService.list_triggers("tenant-1", "app-1")

        assert len(result) == 2
        stmt = session.scalars.call_args.args[0]
        compiled = str(stmt.compile())
        assert "app_triggers.tenant_id" in compiled
        assert "app_triggers.app_id" in compiled

    def test_get_trigger_scopes_to_tenant(self):
        session = MagicMock()
        session.scalar.return_value = _trigger_row()

        with _session(session):
            result = AppTriggerService.get_trigger("tenant-1", "trigger-1")

        assert result is not None
        assert result.id == "trigger-1"
        stmt = session.scalar.call_args.args[0]
        compiled = str(stmt.compile())
        assert "app_triggers.tenant_id" in compiled
        assert "app_triggers.id" in compiled

    def test_get_trigger_returns_none_when_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        with _session(session):
            result = AppTriggerService.get_trigger("tenant-1", "missing")

        assert result is None


class TestCreateTrigger:
    def test_create_flushes_but_does_not_commit(self):
        """create_trigger must leave commit to the caller so the status row
        commits atomically with its owning source row."""
        session = MagicMock()

        result = AppTriggerService.create_trigger(
            tenant_id="tenant-1",
            app_id="app-1",
            trigger_type=AppTriggerType.SCHEDULE,
            title="0 12 * * *",
            source_id="schedule-1",
            session=session,
        )

        session.add.assert_called_once()
        session.flush.assert_called_once()
        session.commit.assert_not_called()

        row = session.add.call_args.args[0]
        assert row.tenant_id == "tenant-1"
        assert row.app_id == "app-1"
        assert row.trigger_type == "schedule"
        assert row.title == "0 12 * * *"
        assert row.source_id == "schedule-1"
        assert row.status == AppTriggerStatus.ENABLED
        assert result is row


class TestUpdateStatus:
    def test_update_status_flips_and_returns_row(self):
        session = MagicMock()
        session.scalar.return_value = _trigger_row()

        with _session(session):
            result = AppTriggerService.update_status(
                "tenant-1", "trigger-1", AppTriggerStatus.DISABLED
            )

        assert result is not None
        assert session.scalar.return_value.status == AppTriggerStatus.DISABLED
        stmt = session.scalar.call_args.args[0]
        assert "app_triggers.tenant_id" in str(stmt.compile())

    def test_update_status_returns_none_when_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        with _session(session):
            result = AppTriggerService.update_status(
                "tenant-1", "missing", AppTriggerStatus.DISABLED
            )

        assert result is None


class TestDeleteTrigger:
    def test_delete_returns_true_when_found(self):
        session = MagicMock()
        session.scalar.return_value = _trigger_row()

        with _session(session):
            result = AppTriggerService.delete_trigger("tenant-1", "trigger-1")

        assert result is True
        session.delete.assert_called_once()

    def test_delete_returns_false_when_missing(self):
        session = MagicMock()
        session.scalar.return_value = None

        with _session(session):
            result = AppTriggerService.delete_trigger("tenant-1", "missing")

        assert result is False
        session.delete.assert_not_called()


class TestMarkRateLimited:
    def test_marks_only_enabled_triggers(self):
        session = MagicMock()
        session.execute.return_value = MagicMock()

        with _session(session):
            AppTriggerService.mark_tenant_triggers_rate_limited("tenant-1")

        session.execute.assert_called_once()
        stmt = session.execute.call_args.args[0]
        compiled = stmt.compile()
        assert "app_triggers.tenant_id" in str(compiled)
        # WHERE scopes to enabled triggers; SET moves them to rate_limited.
        assert AppTriggerStatus.ENABLED.value in compiled.params.values()
        assert AppTriggerStatus.RATE_LIMITED.value in compiled.params.values()
        session.begin.assert_called()

    def test_swallows_exceptions(self):
        session = MagicMock()
        session.execute.side_effect = RuntimeError("db down")

        with _session(session):
            # Should not raise.
            AppTriggerService.mark_tenant_triggers_rate_limited("tenant-1")
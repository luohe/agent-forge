from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from core.plugin.catalog.errors import (
    PluginCatalogNotFoundError,
    PluginCatalogNotListedError,
    PluginCatalogNotUnlistedError,
    PluginCatalogVersionExistsError,
)
from core.plugin.catalog.service import PluginCatalogService, _latest_per_plugin
from core.plugin.entities.plugin import PluginCategory


class _Query:
    def __init__(self, rows):
        self._rows = rows
        self._filters = {}

    def filter_by(self, **kwargs):
        self._filters = kwargs
        return self

    def all(self):
        return [
            row
            for row in self._rows
            if all(getattr(row, key) == value for key, value in self._filters.items())
        ]


class _Session:
    def __init__(self, rows):
        self.rows = list(rows)
        self.added = []

    def query(self, _model):
        return _Query(self.rows)

    def add(self, row):
        self.added.append(row)
        self.rows.append(row)

    def commit(self):
        return None

    def rollback(self):
        return None

    def delete(self, row):
        self.rows = [item for item in self.rows if item is not row]

    def get(self, _model, entry_id):
        return next((row for row in self.rows if row.id == entry_id), None)


def _manifest(version="0.0.2"):
    return SimpleNamespace(
        author="acme",
        name="demo",
        version=version,
        category=PluginCategory.Tool,
        label={"en_US": "Demo"},
        description={"en_US": "A demo"},
        tags=[],
        resource=SimpleNamespace(memory=1024, permission=None),
        model_dump=lambda mode: {"version": version},
    )


def _entry(version, created_at, status="listed"):
    return SimpleNamespace(
        id=f"id-{version}",
        org="acme",
        name="demo",
        version=version,
        uploader_id="user-1",
        status=status,
        created_at=created_at,
        category="tool",
    )


def test_latest_listed_version_wins_over_a_newer_upload_of_an_older_version():
    older_upload = _entry("1.2.0", datetime(2026, 1, 1))
    newer_upload = _entry("1.0.0", datetime(2026, 2, 1))

    latest = _latest_per_plugin([newer_upload, older_upload])

    assert latest == [older_upload]


def test_upload_rejects_an_existing_version_without_touching_it():
    existing = _entry("0.0.1", datetime(2026, 1, 1))
    session = _Session([existing])
    service = PluginCatalogService(SimpleNamespace(session=session))

    with (
        patch("core.plugin.catalog.service.PluginService.upload_pkg", return_value=SimpleNamespace(manifest=_manifest("0.0.1"))),
        patch("core.plugin.catalog.service.storage.save_pkg") as save_pkg,
    ):
        with pytest.raises(PluginCatalogVersionExistsError):
            service.upload("tenant", "user-1", b"pkg")

    save_pkg.assert_not_called()
    assert session.added == []
    assert existing.version == "0.0.1"


def test_upload_adds_a_new_version_and_leaves_the_old_row_unchanged():
    existing = _entry("0.0.1", datetime(2026, 1, 1), status="unlisted")
    session = _Session([existing])
    service = PluginCatalogService(SimpleNamespace(session=session))

    with (
        patch("core.plugin.catalog.service.PluginService.upload_pkg", return_value=SimpleNamespace(manifest=_manifest("0.0.2"))),
        patch("core.plugin.catalog.service.extraction.extract_readme", return_value=None),
        patch("core.plugin.catalog.service.extraction.extract_icon", return_value=None),
        patch("core.plugin.catalog.service.extraction.extract_capabilities", return_value={}),
        patch("core.plugin.catalog.service.domain_scanner.scan_domains", return_value=[]),
        patch("core.plugin.catalog.service.storage.save_pkg", return_value="pkg-key"),
        patch("core.plugin.catalog.service.storage.save_icon", return_value=None),
        patch("core.plugin.catalog.service.storage.save_readme", return_value=None),
    ):
        created = service.upload("tenant", "user-1", b"pkg")

    assert created.version == "0.0.2"
    assert created.status.value == "listed"
    assert existing.version == "0.0.1"
    assert existing.status == "unlisted"
    assert created is not existing


def test_my_plugins_list_shows_only_the_latest_version():
    older = _entry("0.0.1", datetime(2026, 1, 1), status="unlisted")
    newer = _entry("0.0.2", datetime(2026, 1, 2))
    service = PluginCatalogService(SimpleNamespace(session=_Session([older, newer])))

    items, total = service.my_entries("user-1", None, 1, 20)
    summary = service.my_summary("user-1")

    assert total == 1
    assert [item.id for item in items] == ["id-0.0.2"]
    assert summary == {"total": 1, "tool": 1, "trigger": 0, "unlisted": 0}


def test_switch_installed_version_upgrades_to_the_selected_package():
    entry = _entry("0.0.2", datetime(2026, 1, 2))
    entry.pkg_key = "pkg-key"
    service = PluginCatalogService(SimpleNamespace(session=_Session([entry])))
    calls = []

    def upgrade_plugin(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(all_installed=False, task_id="task-1")

    installer = SimpleNamespace(upgrade_plugin=upgrade_plugin)

    with (
        patch("core.plugin.catalog.service.storage.load_pkg", return_value=b"pkg"),
        patch("core.plugin.catalog.service.PluginService.upload_pkg", return_value=SimpleNamespace(unique_identifier="new-id")),
        patch("core.plugin.catalog.service.PluginInstaller", return_value=installer),
        patch("core.plugin.catalog.service.PluginService.invalidate_plugin_model_providers_cache") as invalidate,
    ):
        result = service.switch_installed_version("tenant", entry.id, "old-id")

    assert calls[0][0][0] == "tenant"
    assert calls[0][0][1] == "old-id"
    assert calls[0][0][2] == "new-id"
    invalidate.assert_called_once_with("tenant")
    assert result.task_id == "task-1"


def test_switch_rejects_an_unlisted_version():
    entry = _entry("0.0.1", datetime(2026, 1, 1), status="unlisted")
    service = PluginCatalogService(SimpleNamespace(session=_Session([entry])))

    with pytest.raises(PluginCatalogNotListedError):
        service.switch_installed_version("tenant", entry.id, "old-id")


def test_public_version_list_hides_unlisted_versions():
    listed = _entry("0.0.1", datetime(2026, 1, 1), status="listed")
    unlisted = _entry("0.0.2", datetime(2026, 2, 1), status="unlisted")
    service = PluginCatalogService(SimpleNamespace(session=_Session([listed, unlisted])))

    assert [row.version for row in service.list_versions("acme", "demo")] == ["0.0.1"]
    assert [row.version for row in service.list_versions("acme", "demo", viewer_id="user-1")] == ["0.0.2", "0.0.1"]
    assert [row.version for row in service.list_versions("acme", "demo", viewer_id="someone-else")] == ["0.0.1"]


def test_unlisted_entry_is_visible_only_to_its_uploader():
    entry = _entry("0.0.2", datetime(2026, 2, 1), status="unlisted")
    service = PluginCatalogService(SimpleNamespace(session=_Session([entry])))

    assert service.get_visible_entry(entry.id, "user-1") is entry
    with pytest.raises(PluginCatalogNotFoundError):
        service.get_visible_entry(entry.id, "someone-else")


def test_delete_rejects_a_listed_version():
    existing = _entry("0.0.1", datetime(2026, 1, 1), status="listed")
    session = _Session([existing])
    service = PluginCatalogService(SimpleNamespace(session=session))

    with pytest.raises(PluginCatalogNotUnlistedError):
        service.delete("user-1", existing.id)

    assert existing in session.rows


def test_delete_removes_an_unlisted_version_and_its_bytes():
    existing = _entry("0.0.1", datetime(2026, 1, 1), status="unlisted")
    existing.pkg_key = "plugin-catalog/id-0.0.1.difypkg"
    existing.icon_key = "plugin-catalog/id-0.0.1.icon"
    existing.readme_key = None
    session = _Session([existing])
    service = PluginCatalogService(SimpleNamespace(session=session))

    with patch("core.plugin.catalog.service.storage.delete_keys") as delete_keys:
        service.delete("user-1", existing.id)

    assert existing not in session.rows
    delete_keys.assert_called_once_with(existing.pkg_key, existing.icon_key, None)

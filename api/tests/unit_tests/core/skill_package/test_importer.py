"""PackageImporter / SkillHubAdapter 单测。"""

from __future__ import annotations

import io
import zipfile
from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.skill_package.adapters.skillhub import SkillHubAdapter
from core.skill_package.errors import SkillPackageInvalidError, SkillPackageMultiSkillError
from core.skill_package.importer import ImportSourceMeta, PackageImporter
from core.skill_package.skill_md import parse_skill_md


def _zip_bytes(mapping: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w") as zf:
        for name, text in mapping.items():
            zf.writestr(name, text)
    return buffer.getvalue()


_SKILL_MD = """---
name: oa-helper
description: Query OA todos.
---

# OA Helper
"""


def test_parse_skill_md_requires_name_and_description():
    with pytest.raises(SkillPackageInvalidError):
        parse_skill_md("# only body\n")


def test_parse_skill_md_reads_version():
    meta = parse_skill_md(
        "---\nname: demo\ndescription: d\nversion: 1.2.3\n---\n# body\n"
    )
    assert meta.version == "1.2.3"
    assert parse_skill_md("---\nname: demo\ndescription: d\n---\n").version is None


def test_skillhub_strips_shell_and_reads_single_skill():
    raw = _zip_bytes(
        {
            "skills-35316-v5/oa-helper/SKILL.md": _SKILL_MD,
            "skills-35316-v5/oa-helper/scripts/run.sh": "echo hi\n",
        }
    )
    normalized = SkillHubAdapter().normalize(raw)
    assert "SKILL.md" in normalized.files
    assert normalized.skill_dirname == "oa-helper"
    meta = parse_skill_md(normalized.files["SKILL.md"].decode())
    assert meta.name == "oa-helper"


def test_multi_skill_rejected():
    raw = _zip_bytes(
        {
            "a/SKILL.md": _SKILL_MD,
            "b/SKILL.md": _SKILL_MD.replace("oa-helper", "other"),
        }
    )
    with pytest.raises(SkillPackageMultiSkillError):
        SkillHubAdapter().normalize(raw)


def test_path_traversal_rejected():
    raw = _zip_bytes({"../evil/SKILL.md": _SKILL_MD})
    with pytest.raises(SkillPackageInvalidError):
        SkillHubAdapter().normalize(raw)


class _Query:
    def __init__(self, rows):
        self._rows = list(rows)
        self._filters: dict = {}

    def filter_by(self, **kwargs):
        self._filters.update(kwargs)
        return self

    def order_by(self, *_args):
        return self

    def _matched(self):
        out = []
        for row in self._rows:
            if all(getattr(row, key, None) == value for key, value in self._filters.items()):
                out.append(row)
        return out

    def one_or_none(self):
        rows = self._matched()
        return rows[0] if rows else None

    def first(self):
        return self.one_or_none()


class _Session:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.added = []

    def query(self, _model):
        return _Query(self.rows)

    def add(self, row):
        if not getattr(row, "id", None):
            row.id = f"pkg-{len(self.rows) + 1}"
        if not getattr(row, "created_at", None):
            row.created_at = datetime(2026, 12, 10)
        self.added.append(row)
        self.rows.append(row)

    def flush(self):
        return None

    @contextmanager
    def begin_nested(self):
        yield


def test_same_version_label_different_content_is_new_package():
    raw_a = _zip_bytes({"oa-helper/SKILL.md": _SKILL_MD})
    raw_b = _zip_bytes(
        {
            "oa-helper/SKILL.md": _SKILL_MD.replace("Query OA todos.", "Query OA todos v2."),
        }
    )
    db = SimpleNamespace(session=_Session())
    importer = PackageImporter(db)
    source = ImportSourceMeta(source_type="skillhub", source_ref="35316", source_version="5")
    with patch("core.skill_package.importer.package_storage.save_package", return_value="k1"):
        first = importer.import_zip(tenant_id="tenant-1", zip_bytes=raw_a, source=source)
    with patch("core.skill_package.importer.package_storage.save_package", return_value="k2"):
        second = importer.import_zip(tenant_id="tenant-1", zip_bytes=raw_b, source=source)
    assert first.created is True
    assert second.created is True
    assert first.package.sha256 != second.package.sha256
    assert first.package.source_version == "5"
    assert second.package.source_version == "5"


def test_import_zip_idempotent_by_source_and_sha256():
    raw = _zip_bytes({"oa-helper/SKILL.md": _SKILL_MD})
    db = SimpleNamespace(session=_Session())
    importer = PackageImporter(db)

    with patch("core.skill_package.importer.package_storage.save_package", return_value="skill-packages/t/p.zip"):
        first = importer.import_zip(
            tenant_id="tenant-1",
            zip_bytes=raw,
            source=ImportSourceMeta(source_type="skillhub", source_ref="35316", source_version="5"),
            imported_by="user-1",
        )
    assert first.created is True
    assert first.package.name == "oa-helper"

    db2 = SimpleNamespace(session=_Session([first.package]))
    importer2 = PackageImporter(db2)
    with patch("core.skill_package.importer.package_storage.save_package") as save_mock:
        second = importer2.import_zip(
            tenant_id="tenant-1",
            zip_bytes=raw,
            source=ImportSourceMeta(source_type="skillhub", source_ref="35316", source_version="5"),
        )
    assert second.created is False
    assert second.package is first.package
    save_mock.assert_not_called()


def test_upload_import_uses_skill_md_version_and_rejects_missing():
    with_version = _zip_bytes(
        {
            "oa-helper/SKILL.md": (
                "---\nname: oa-helper\ndescription: Query OA todos.\nversion: 2.1.0\n---\n# OA Helper\n"
            )
        }
    )
    without_version = _zip_bytes({"oa-helper/SKILL.md": _SKILL_MD})
    importer = PackageImporter(SimpleNamespace(session=_Session()))
    with patch("core.skill_package.importer.package_storage.save_package", return_value="k1"):
        result = importer.import_zip(
            tenant_id="tenant-1",
            zip_bytes=with_version,
            source=ImportSourceMeta(source_type="upload", source_ref="up_ver", source_version=None),
        )
    assert result.package.source_version == "2.1.0"

    with pytest.raises(SkillPackageInvalidError, match="version"):
        importer.import_zip(
            tenant_id="tenant-1",
            zip_bytes=without_version,
            source=ImportSourceMeta(source_type="upload", source_ref="up_no_ver", source_version=None),
        )


def test_cross_source_same_content_reuses_storage_key():
    raw = _zip_bytes({"oa-helper/SKILL.md": _SKILL_MD})
    session = _Session()
    importer = PackageImporter(SimpleNamespace(session=session))

    with patch("core.skill_package.importer.package_storage.save_package", return_value="shared-key") as save_mock:
        first = importer.import_zip(
            tenant_id="tenant-1",
            zip_bytes=raw,
            source=ImportSourceMeta(source_type="upload", source_ref="up_1", source_version="1"),
        )
        second = importer.import_zip(
            tenant_id="tenant-1",
            zip_bytes=raw,
            source=ImportSourceMeta(source_type="skillhub", source_ref="35316", source_version="24"),
        )

    assert first.created is True
    assert second.created is True
    assert first.package.id != second.package.id
    assert first.package.storage_key == "shared-key"
    assert second.package.storage_key == "shared-key"
    assert first.package.source_type == "upload"
    assert second.package.source_type == "skillhub"
    assert save_mock.call_count == 1

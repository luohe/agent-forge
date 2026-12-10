"""SkillPackageService 阶段 2 单测。"""

from __future__ import annotations

import io
import zipfile
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from core.skill_package.errors import (
    SkillAgentNotFoundError,
    SkillBindFailedError,
    SkillNotBoundError,
    SkillPackageInvalidError,
    SkillPackageInUseError,
    SkillPackageNotFoundError,
    SkillPackageVersionExistsError,
    SkillUnbindInUseError,
)
from core.skill_package.importer import ImportResult
from core.skill_package.service import SkillPackageService
from core.skill_package.skill_md import SkillMdMeta
from models.skill_package import SkillBinding, SkillBindingStatus, SkillPackageSourceType, SkillPackageVersion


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


class _Query:
    def __init__(self, rows):
        self._rows = list(rows)
        self._filters: dict = {}
        self._order_desc = False
        self._in_filters: dict = {}
        self._eq_filters: list = []

    def filter_by(self, **kwargs):
        self._filters.update(kwargs)
        return self

    def filter(self, *args):
        for expr in args:
            left = getattr(expr, "left", None)
            right = getattr(expr, "right", None)
            op = getattr(getattr(expr, "operator", None), "__name__", "") or type(expr).__name__
            key = getattr(left, "key", None) or getattr(left, "name", None)
            if key is None:
                continue
            if "in_" in op.lower() or op == "In":
                values = list(getattr(right, "value", None) or [])
                if not values:
                    try:
                        values = list(right)
                    except TypeError:
                        values = []
                self._in_filters[key] = set(values)
            else:
                self._eq_filters.append((key, getattr(right, "value", right)))
        return self

    def order_by(self, *_args):
        self._order_desc = True
        return self

    def _matched(self):
        out = []
        for row in self._rows:
            if not all(getattr(row, key, None) == value for key, value in self._filters.items()):
                continue
            ok = True
            for key, value in self._eq_filters:
                if getattr(row, key, None) != value:
                    ok = False
                    break
            if not ok:
                continue
            for key, values in self._in_filters.items():
                if getattr(row, key, None) not in values:
                    ok = False
                    break
            if ok:
                out.append(row)
        return out

    def all(self):
        rows = self._matched()
        if self._order_desc and rows and hasattr(rows[0], "bound_at"):
            rows = sorted(rows, key=lambda r: getattr(r, "bound_at", None) or datetime.min, reverse=True)
        elif self._order_desc and rows and hasattr(rows[0], "created_at"):
            rows = sorted(
                rows,
                key=lambda r: (
                    getattr(r, "created_at", None) or datetime.min,
                    str(getattr(r, "id", "") or ""),
                ),
                reverse=True,
            )
        return rows

    def one_or_none(self):
        rows = self._matched()
        return rows[0] if rows else None

    def first(self):
        return self.one_or_none()


class _Session:
    def __init__(self, *, agents=None, bindings=None, packages=None, drafts=None, snapshots=None):
        self.agents = {a.id: a for a in (agents or [])}
        self.bindings = list(bindings or [])
        self.packages = list(packages or [])
        self.drafts = list(drafts or [])
        self.snapshots = {s.id: s for s in (snapshots or [])}
        self.deleted = []
        self.committed = False

    def query(self, model):
        from models.agent import Agent

        if model is SkillBinding:
            return _Query(self.bindings)
        if model is SkillPackageVersion:
            return _Query(self.packages)
        if model is Agent or getattr(model, "__name__", "") == "Agent":
            return _Query(list(self.agents.values()))
        return _Query([])

    def get(self, model, pk):
        from models.agent import Agent, AgentConfigSnapshot

        if model is Agent or getattr(model, "__name__", "") == "Agent":
            return self.agents.get(pk)
        if model is SkillPackageVersion:
            for package in self.packages:
                if package.id == pk:
                    return package
            return None
        if model is AgentConfigSnapshot:
            return self.snapshots.get(pk)
        return None

    def scalar(self, _stmt):
        return self.drafts[0] if self.drafts else None

    def add(self, row):
        if isinstance(row, SkillBinding):
            if not getattr(row, "id", None):
                row.id = f"bind-{len(self.bindings) + 1}"
            if not getattr(row, "bound_at", None):
                row.bound_at = datetime(2026, 12, 10)
            if not getattr(row, "updated_at", None):
                row.updated_at = datetime(2026, 12, 10)
            self.bindings.append(row)
        elif isinstance(row, SkillPackageVersion):
            self.packages.append(row)

    def delete(self, row):
        self.deleted.append(row)
        if row in self.bindings:
            self.bindings.remove(row)
        if row in self.packages:
            self.packages.remove(row)

    def flush(self):
        return None

    def commit(self):
        self.committed = True


def _agent(agent_id="agent-1", tenant_id="tenant-1", snapshot_id=None):
    return SimpleNamespace(id=agent_id, tenant_id=tenant_id, active_config_snapshot_id=snapshot_id)


def _package(**overrides):
    data = {
        "id": "pkg-1",
        "tenant_id": "tenant-1",
        "source_type": SkillPackageSourceType.SKILLHUB.value,
        "source_ref": "35316",
        "name": "oa-helper",
        "storage_key": "k",
        "size": 10,
        "sha256": "abc123456789",
        "source_version": "24",
        "description": "Query OA todos.",
        "skill_md_excerpt": _SKILL_MD,
        "warnings": [],
        "imported_by": "user-1",
        "created_at": datetime(2026, 12, 10),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _binding(**overrides):
    data = {
        "id": "bind-1",
        "tenant_id": "tenant-1",
        "agent_id": "agent-1",
        "source_type": SkillPackageSourceType.SKILLHUB.value,
        "source_ref": "35316",
        "remote_versions": ["24", "23"],
        "title": "OA流程待办助手",
        "author": "joyclaw",
        "description": "desc",
        "status": SkillBindingStatus.BOUND.value,
        "bound_by": "user-1",
        "bound_at": datetime(2026, 12, 10),
        "updated_at": datetime(2026, 12, 10),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_list_bindings_requires_agent():
    with pytest.raises(SkillAgentNotFoundError):
        SkillPackageService(_Session()).list_bindings(tenant_id="tenant-1", agent_id="missing")


def test_bind_imports_zip_and_upserts_binding():
    session = _Session(agents=[_agent()])
    package = _package()
    service = SkillPackageService(session)
    with patch.object(
        service._importer,
        "import_zip",
        return_value=ImportResult(package=package, created=True, normalized=MagicMock()),
    ):
        result = service.bind(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            remote_versions=["24", "23"],
            zip_bytes=_zip_bytes({"oa-helper/SKILL.md": _SKILL_MD}),
            source_version="24",
            skill_name="oa-helper",
            title="OA流程待办助手",
            author="joyclaw",
        )
    assert session.committed is True
    assert result["latest_version"] == "24"
    assert len(session.bindings) == 1


def test_bind_with_zip_requires_platform_source_version_and_name():
    session = _Session(agents=[_agent()])
    with pytest.raises(SkillBindFailedError, match="source_version"):
        SkillPackageService(session).bind(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            remote_versions=["24", "23"],
            zip_bytes=b"zip",
        )
    with pytest.raises(SkillBindFailedError, match="skill_name"):
        SkillPackageService(session).bind(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            remote_versions=["24"],
            zip_bytes=b"zip",
            source_version="24",
        )


def test_bind_rejects_platform_name_mismatch():
    session = _Session(agents=[_agent()])
    package = _package(name="oa-helper")
    service = SkillPackageService(session)
    with (
        patch.object(
            service._importer,
            "import_zip",
            return_value=ImportResult(package=package, created=True, normalized=MagicMock()),
        ),
        pytest.raises(SkillBindFailedError, match="platform skill name"),
    ):
        service.bind(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            remote_versions=["24"],
            zip_bytes=b"zip",
            source_version="24",
            skill_name="other-name",
        )
    assert session.committed is False


def test_bind_without_zip_reuses_existing_package():
    session = _Session(agents=[_agent()], packages=[_package()])
    result = SkillPackageService(session).bind(
        tenant_id="tenant-1",
        agent_id="agent-1",
        account_id="user-1",
        source_type="skillhub",
        source_ref="35316",
        remote_versions=["24"],
        zip_bytes=None,
        title="OA",
    )
    assert result["source_ref"] == "35316"
    assert session.committed is True


def test_bind_upload_expands_remote_versions_from_package_library():
    older = _package(
        id="pkg-old",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_lib",
        name="demo-upload-skill",
        source_version="1.0.0",
        sha256="oldhash00",
        created_at=datetime(2026, 12, 9),
    )
    newer = _package(
        id="pkg-new",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_lib",
        name="demo-upload-skill",
        source_version="1.1.0",
        sha256="newhash00",
        created_at=datetime(2026, 12, 10),
    )
    session = _Session(agents=[_agent()], packages=[older, newer])
    result = SkillPackageService(session).bind(
        tenant_id="tenant-1",
        agent_id="agent-1",
        account_id="user-1",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_lib",
        remote_versions=["1.1.0"],
        zip_bytes=None,
        title="demo-upload-skill",
    )
    assert result["remote_versions"] == ["1.1.0", "1.0.0"]
    assert result["latest_version"] == "1.1.0"


def test_bind_without_zip_fails_when_no_package():
    with pytest.raises(SkillBindFailedError):
        SkillPackageService(_Session(agents=[_agent()])).bind(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            remote_versions=["24"],
            zip_bytes=None,
        )


def test_sync_requires_bound_and_imports():
    package = _package(id="pkg-2", source_version="23", sha256="def")
    session = _Session(agents=[_agent()], bindings=[_binding()], packages=[package])
    service = SkillPackageService(session)
    with patch.object(
        service._importer,
        "import_zip",
        return_value=ImportResult(package=package, created=False, normalized=MagicMock()),
    ):
        result = service.sync(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            source_version="23",
            skill_name="oa-helper",
            zip_bytes=b"zip",
        )
    assert result["source_version"] == "23"
    assert session.committed is True


def test_sync_not_bound():
    with pytest.raises(SkillNotBoundError):
        SkillPackageService(_Session(agents=[_agent()])).sync(
            tenant_id="tenant-1",
            agent_id="agent-1",
            account_id="user-1",
            source_type="skillhub",
            source_ref="35316",
            source_version="23",
            zip_bytes=b"zip",
        )


def test_unbind_blocked_when_draft_installs_package():
    package = _package()
    draft = SimpleNamespace(
        config_snapshot_dict={"config_skills": [{"file_kind": "package", "package_version_id": package.id}]}
    )
    session = _Session(agents=[_agent()], bindings=[_binding()], packages=[package], drafts=[draft])
    with pytest.raises(SkillUnbindInUseError):
        SkillPackageService(session).unbind(
            tenant_id="tenant-1", agent_id="agent-1", source_type="skillhub", source_ref="35316"
        )


def test_unbind_succeeds_when_not_installed():
    binding = _binding()
    session = _Session(agents=[_agent()], bindings=[binding], packages=[_package()])
    SkillPackageService(session).unbind(
        tenant_id="tenant-1", agent_id="agent-1", source_type="skillhub", source_ref="35316"
    )
    assert binding in session.deleted
    assert session.committed is True


def test_unbind_tool_file_does_not_block():
    draft = SimpleNamespace(
        config_snapshot_dict={"config_skills": [{"file_kind": "tool_file", "file_id": "f1", "name": "oa-helper"}]}
    )
    session = _Session(agents=[_agent()], bindings=[_binding()], drafts=[draft])
    SkillPackageService(session).unbind(
        tenant_id="tenant-1", agent_id="agent-1", source_type="skillhub", source_ref="35316"
    )
    assert session.committed is True


def _upload_meta(*, name="demo-upload-skill", version="1.0.0", description="d"):
    return SkillMdMeta(name=name, description=description, body="# body\n", warnings=[], version=version)


def test_upload_and_bind_creates_upload_source_without_binding():
    package = _package(
        id="pkg-up",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_abc",
        name="demo-upload-skill",
        source_version="1.0.0",
        sha256="feedface00",
    )
    session = _Session(agents=[_agent()], packages=[package])
    service = SkillPackageService(session)
    with (
        patch.object(
            service._importer,
            "inspect_zip",
            return_value=(_upload_meta(), "feedface00", MagicMock()),
        ),
        patch.object(
            service._importer,
            "import_zip",
            return_value=ImportResult(package=package, created=True, normalized=MagicMock()),
        ),
    ):
        result = service.upload_and_bind(
            tenant_id="tenant-1", agent_id="agent-1", account_id="user-1", zip_bytes=b"zip"
        )
    assert result["binding"] is None
    assert result["package_version"]["source_version"] == "1.0.0"
    assert session.bindings == []
    assert session.committed is True


def test_upload_and_bind_reuses_source_and_refreshes_existing_binding():
    existing = _package(
        id="pkg-old",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_same",
        name="demo-upload-skill",
        source_version="1.0.0",
        sha256="oldhash00",
        created_at=datetime(2026, 12, 9),
    )
    newer = _package(
        id="pkg-new",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_same",
        name="demo-upload-skill",
        source_version="1.1.0",
        sha256="newhash00",
        created_at=datetime(2026, 12, 10),
    )
    binding = _binding(
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_same",
        remote_versions=["1.0.0"],
        title="demo-upload-skill",
    )
    session = _Session(agents=[_agent()], packages=[existing], bindings=[binding])
    service = SkillPackageService(session)

    def _import_zip(**_kwargs):
        session.packages.append(newer)
        return ImportResult(package=newer, created=True, normalized=MagicMock())

    with (
        patch.object(
            service._importer,
            "inspect_zip",
            return_value=(_upload_meta(version="1.1.0"), "newhash00", MagicMock()),
        ),
        patch.object(service._importer, "import_zip", side_effect=_import_zip),
    ):
        result = service.upload_and_bind(
            tenant_id="tenant-1", agent_id="agent-1", account_id="user-1", zip_bytes=b"zip"
        )
    assert result["binding"] is not None
    assert result["binding"]["source_ref"] == "up_same"
    assert result["binding"]["remote_versions"] == ["1.1.0", "1.0.0"]
    assert result["binding"]["latest_version"] == "1.1.0"
    assert binding.remote_versions == ["1.1.0", "1.0.0"]


def test_upload_and_bind_pins_uploaded_version_as_latest_on_tie():
    """同秒入库时仍以本次上传版本作为 catalog head。"""
    existing = _package(
        id="pkg-z",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_tie",
        name="demo-upload-skill",
        source_version="1.0.0",
        sha256="oldhash00",
        created_at=datetime(2026, 12, 10, 12, 0, 0),
    )
    newer = _package(
        id="pkg-a",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_tie",
        name="demo-upload-skill",
        source_version="1.1.0",
        sha256="newhash00",
        created_at=datetime(2026, 12, 10, 12, 0, 0),
    )
    binding = _binding(
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_tie",
        remote_versions=["1.0.0"],
        title="demo-upload-skill",
    )
    session = _Session(agents=[_agent()], packages=[existing], bindings=[binding])
    service = SkillPackageService(session)

    def _import_zip(**_kwargs):
        session.packages.append(newer)
        return ImportResult(package=newer, created=True, normalized=MagicMock())

    with (
        patch.object(
            service._importer,
            "inspect_zip",
            return_value=(_upload_meta(version="1.1.0"), "newhash00", MagicMock()),
        ),
        patch.object(service._importer, "import_zip", side_effect=_import_zip),
    ):
        result = service.upload_and_bind(
            tenant_id="tenant-1", agent_id="agent-1", account_id="user-1", zip_bytes=b"zip"
        )
    assert result["binding"]["remote_versions"][0] == "1.1.0"
    assert result["binding"]["latest_version"] == "1.1.0"


def test_upload_and_bind_rejects_overwrite_of_existing_version():
    existing = _package(
        id="pkg-old",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_same",
        name="demo-upload-skill",
        source_version="1.0.0",
        sha256="oldhash00",
    )
    session = _Session(agents=[_agent()], packages=[existing])
    service = SkillPackageService(session)
    with patch.object(
        service._importer,
        "inspect_zip",
        return_value=(_upload_meta(version="1.0.0"), "different1", MagicMock()),
    ):
        with pytest.raises(SkillPackageVersionExistsError):
            service.upload_and_bind(
                tenant_id="tenant-1", agent_id="agent-1", account_id="user-1", zip_bytes=b"zip"
            )


def test_upload_and_bind_rejects_missing_skill_md_version():
    session = _Session(agents=[_agent()])
    service = SkillPackageService(session)
    with patch.object(
        service._importer,
        "inspect_zip",
        return_value=(_upload_meta(version=None), "feedface00", MagicMock()),
    ):
        with pytest.raises(SkillPackageInvalidError, match="version"):
            service.upload_and_bind(
                tenant_id="tenant-1", agent_id="agent-1", account_id="user-1", zip_bytes=b"zip"
            )


def test_list_upload_unbound_excludes_bound_source():
    bound_pkg = _package(id="pkg-bound", source_type="upload", source_ref="up_1", created_at=datetime(2026, 12, 9))
    free_pkg = _package(
        id="pkg-free",
        source_type="upload",
        source_ref="up_2",
        name="week-report",
        created_at=datetime(2026, 12, 10),
    )
    session = _Session(
        agents=[_agent()],
        packages=[bound_pkg, free_pkg],
        bindings=[_binding(source_type="upload", source_ref="up_1")],
    )
    data = SkillPackageService(session).list_packages(
        tenant_id="tenant-1", source_type="upload", unbound_for_agent="agent-1"
    )
    assert [item["id"] for item in data] == ["pkg-free"]


def test_list_upload_unbound_keeps_newest_when_created_at_ties():
    older = _package(
        id="pkg-a",
        source_type="upload",
        source_ref="up_tie",
        name="tie-skill",
        source_version="1.0.0",
        created_at=datetime(2026, 12, 10, 12, 0, 0),
    )
    newer = _package(
        id="pkg-z",
        source_type="upload",
        source_ref="up_tie",
        name="tie-skill",
        source_version="1.1.0",
        created_at=datetime(2026, 12, 10, 12, 0, 0),
    )
    session = _Session(agents=[_agent()], packages=[older, newer])
    data = SkillPackageService(session).list_packages(
        tenant_id="tenant-1", source_type="upload", unbound_for_agent="agent-1"
    )
    assert len(data) == 1
    assert data[0]["id"] == "pkg-z"
    assert data[0]["source_version"] == "1.1.0"


def test_delete_upload_package_removes_source_and_storage():
    package = _package(
        id="pkg-up",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_1",
        source_version="1.0.0",
        storage_key="upload-key",
    )
    session = _Session(agents=[_agent()], packages=[package])
    service = SkillPackageService(session)
    with patch("core.skill_package.service.package_storage.delete_package") as delete_mock:
        service.delete_upload_package(tenant_id="tenant-1", package_version_id="pkg-up")
    assert package in session.deleted
    assert session.packages == []
    delete_mock.assert_called_once_with("upload-key")
    assert session.committed is True


def test_delete_upload_package_rejects_bound_or_skillhub():
    upload = _package(
        id="pkg-up",
        source_type=SkillPackageSourceType.UPLOAD.value,
        source_ref="up_1",
        source_version="1.0.0",
    )
    hub = _package(id="pkg-hub")
    bound_session = _Session(
        agents=[_agent()],
        packages=[upload],
        bindings=[_binding(source_type="upload", source_ref="up_1")],
    )
    with pytest.raises(SkillPackageInUseError):
        SkillPackageService(bound_session).delete_upload_package(
            tenant_id="tenant-1", package_version_id="pkg-up"
        )
    with pytest.raises(SkillPackageInvalidError, match="upload"):
        SkillPackageService(_Session(packages=[hub])).delete_upload_package(
            tenant_id="tenant-1", package_version_id="pkg-hub"
        )


def test_get_package_cross_tenant_404():
    session = _Session(packages=[_package(tenant_id="other")])
    with pytest.raises(SkillPackageNotFoundError):
        SkillPackageService(session).get_package(tenant_id="tenant-1", package_version_id="pkg-1")


def test_list_bindings_batches_synced_versions():
    session = _Session(agents=[_agent()], bindings=[_binding()], packages=[_package()])
    data = SkillPackageService(session).list_bindings(tenant_id="tenant-1", agent_id="agent-1")
    assert data[0]["synced_versions"][0]["package_version_id"] == "pkg-1"
    assert data[0]["synced_versions"][0]["skill_md"] == _SKILL_MD

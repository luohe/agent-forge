"""reconcile_skills 物化单测（workspace mock）。"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

from core.skill_package.reconcile import (
    DesiredSkillPackage,
    desired_packages_from_config,
    reconcile_skills,
)
from models.skill_package import SkillPackageVersion


def _zip_bytes(mapping: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w") as zf:
        for name, text in mapping.items():
            zf.writestr(name, text)
    return buffer.getvalue()


class FakeWorkspace:
    def __init__(self):
        self.dirs: set[str] = set()
        self.files: dict[str, bytes] = {}
        self.deleted: list[str] = []

    def list_entries(self, path: str) -> list[dict]:
        if path not in self.dirs and not any(f.startswith(path + "/") for f in self.files):
            raise FileNotFoundError(path)
        prefix = path.rstrip("/") + "/"
        names: set[str] = set()
        for directory in self.dirs:
            if directory.startswith(prefix):
                rest = directory[len(prefix) :]
                if rest and "/" not in rest:
                    names.add(rest)
        for file_path in self.files:
            if file_path.startswith(prefix):
                rest = file_path[len(prefix) :]
                first = rest.split("/", 1)[0]
                if first:
                    names.add(first)
        return [{"name": name, "kind": "directory"} for name in sorted(names)]

    def read_text(self, path: str) -> str | None:
        data = self.files.get(path)
        return data.decode() if data is not None else None

    def write_text(self, path: str, content: str) -> None:
        parent = "/".join(path.split("/")[:-1])
        if parent:
            self.create_directory(parent, parents=True)
        self.files[path] = content.encode()

    def upload_bytes(self, path: str, filename: str, content: bytes) -> None:
        assert path.endswith(filename)
        parent = "/".join(path.split("/")[:-1])
        if parent:
            self.create_directory(parent, parents=True)
        self.files[path] = content

    def delete_directory(self, path: str, *, recursive: bool = True) -> None:
        present = path in self.dirs or any(f.startswith(path + "/") for f in self.files)
        if not present:
            raise FileNotFoundError(path)
        self.deleted.append(path)
        self.dirs = {d for d in self.dirs if d != path and not d.startswith(path + "/")}
        self.files = {f: v for f, v in self.files.items() if f != path and not f.startswith(path + "/")}

    def create_directory(self, path: str, *, parents: bool = True) -> None:
        parts = path.split("/")
        for i in range(len(parts)):
            self.dirs.add("/".join(parts[: i + 1]))


class _Session:
    def __init__(self, packages):
        self._packages = {p.id: p for p in packages}

    def get(self, model, pk):
        if model is SkillPackageVersion or getattr(model, "__name__", "") == "SkillPackageVersion":
            return self._packages.get(pk)
        return None


def test_desired_packages_from_config_filters_package_only():
    config = SimpleNamespace(
        config_skills=[
            SimpleNamespace(
                model_dump=lambda mode="json": {
                    "name": "oa-helper",
                    "file_kind": "package",
                    "package_version_id": "pkg-1",
                    "is_missing": False,
                }
            ),
            SimpleNamespace(
                model_dump=lambda mode="json": {
                    "name": "legacy",
                    "file_kind": "tool_file",
                    "file_id": "f1",
                    "is_missing": False,
                }
            ),
        ]
    )
    desired = desired_packages_from_config(config)
    assert desired == [DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")]


def test_reconcile_installs_and_writes_marker():
    package = SimpleNamespace(
        id="pkg-1",
        tenant_id="tenant-1",
        storage_key="skill-packages/t/p.zip",
    )
    session = _Session([package])
    workspace = FakeWorkspace()
    raw = _zip_bytes({"oa-helper/SKILL.md": "---\nname: oa-helper\ndescription: d\n---\n# hi\n"})

    with patch("core.skill_package.reconcile.package_storage.load_package", return_value=raw):
        result = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")],
        )

    assert result.installed == ["oa-helper"]
    assert workspace.files[".claude/skills/oa-helper/.agentforge-package-id"] == b"pkg-1"
    assert b"oa-helper" in workspace.files[".claude/skills/oa-helper/SKILL.md"]


def test_reconcile_skips_same_package_version_id():
    package = SimpleNamespace(id="pkg-1", tenant_id="tenant-1", storage_key="k")
    session = _Session([package])
    workspace = FakeWorkspace()
    workspace.create_directory(".claude/skills/oa-helper", parents=True)
    workspace.write_text(".claude/skills/oa-helper/.agentforge-package-id", "pkg-1")
    workspace.write_text(".claude/skills/oa-helper/SKILL.md", "# existing\n")

    with patch("core.skill_package.reconcile.package_storage.load_package") as load_mock:
        result = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")],
        )

    assert result.skipped == ["oa-helper"]
    load_mock.assert_not_called()
    assert workspace.files[".claude/skills/oa-helper/SKILL.md"] == b"# existing\n"


def test_reconcile_replaces_on_package_version_change():
    package = SimpleNamespace(id="pkg-2", tenant_id="tenant-1", storage_key="k2")
    session = _Session([package])
    workspace = FakeWorkspace()
    workspace.create_directory(".claude/skills/oa-helper", parents=True)
    workspace.write_text(".claude/skills/oa-helper/.agentforge-package-id", "pkg-1")
    workspace.write_text(".claude/skills/oa-helper/SKILL.md", "# old\n")
    raw = _zip_bytes({"oa-helper/SKILL.md": "# new\n"})

    with patch("core.skill_package.reconcile.package_storage.load_package", return_value=raw):
        result = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-2")],
        )

    assert result.installed == ["oa-helper"]
    assert workspace.files[".claude/skills/oa-helper/.agentforge-package-id"] == b"pkg-2"
    assert b"# new" in workspace.files[".claude/skills/oa-helper/SKILL.md"]


def test_reconcile_removes_stale_managed_skill():
    session = _Session([])
    workspace = FakeWorkspace()
    workspace.create_directory(".claude/skills/gone", parents=True)
    workspace.write_text(".claude/skills/gone/.agentforge-package-id", "pkg-old")
    workspace.write_text(".claude/skills/gone/SKILL.md", "# bye\n")

    result = reconcile_skills(session=session, tenant_id="tenant-1", workspace=workspace, desired=[])
    assert result.removed == ["gone"]
    assert ".claude/skills/gone/SKILL.md" not in workspace.files


def test_reconcile_leaves_unmanaged_directory_alone():
    session = _Session([])
    workspace = FakeWorkspace()
    workspace.create_directory(".claude/skills/hand-edit", parents=True)
    workspace.write_text(".claude/skills/hand-edit/SKILL.md", "# mine\n")

    result = reconcile_skills(session=session, tenant_id="tenant-1", workspace=workspace, desired=[])
    assert result.removed == []
    assert workspace.files[".claude/skills/hand-edit/SKILL.md"] == b"# mine\n"


def test_reconcile_cleans_partial_install_so_retry_can_succeed():
    package = SimpleNamespace(id="pkg-1", tenant_id="tenant-1", storage_key="k")
    session = _Session([package])
    workspace = FakeWorkspace()
    raw = _zip_bytes({"oa-helper/SKILL.md": "# ok\n", "oa-helper/extra.md": "# x\n"})

    calls = {"n": 0}
    real_upload = workspace.upload_bytes

    def flaky_upload(path: str, filename: str, content: bytes) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("upload boom")
        real_upload(path, filename, content)

    workspace.upload_bytes = flaky_upload  # type: ignore[method-assign]
    with patch("core.skill_package.reconcile.package_storage.load_package", return_value=raw):
        failed = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")],
        )
    assert failed.failed == ["oa-helper"]
    assert ".claude/skills/oa-helper" not in workspace.dirs
    assert not any(path.startswith(".claude/skills/oa-helper/") for path in workspace.files)

    workspace.upload_bytes = real_upload  # type: ignore[method-assign]
    with patch("core.skill_package.reconcile.package_storage.load_package", return_value=raw):
        ok = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")],
        )
    assert ok.installed == ["oa-helper"]
    assert workspace.files[".claude/skills/oa-helper/.agentforge-package-id"] == b"pkg-1"


def test_reconcile_marks_cross_tenant_package_missing():
    package = SimpleNamespace(id="pkg-1", tenant_id="other-tenant", storage_key="k")
    session = _Session([package])
    workspace = FakeWorkspace()
    with patch("core.skill_package.reconcile.package_storage.load_package") as load_mock:
        result = reconcile_skills(
            session=session,
            tenant_id="tenant-1",
            workspace=workspace,
            desired=[DesiredSkillPackage(name="oa-helper", package_version_id="pkg-1")],
        )
    assert result.failed == ["oa-helper"]
    load_mock.assert_not_called()

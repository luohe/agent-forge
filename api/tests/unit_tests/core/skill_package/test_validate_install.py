"""validate_install / AgentConfigSkillRefConfig package 双轨单测。"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from core.skill_package.errors import (
    SkillInstallNameMismatchError,
    SkillNameConflictError,
    SkillNotBoundError,
    SkillPackageNotFoundError,
)
from core.skill_package.validate_install import validate_install
from models.agent_config_entities import AgentConfigSkillRefConfig
from models.skill_package import SkillBinding, SkillBindingStatus, SkillPackageVersion


class _Query:
    def __init__(self, rows):
        self._rows = list(rows)
        self._filters: dict = {}

    def filter_by(self, **kwargs):
        self._filters.update(kwargs)
        return self

    def one_or_none(self):
        for row in self._rows:
            if all(getattr(row, key, None) == value for key, value in self._filters.items()):
                return row
        return None


class _Session:
    def __init__(self, *, packages=None, bindings=None):
        self.packages = {p.id: p for p in (packages or [])}
        self.bindings = list(bindings or [])

    def get(self, model, pk):
        if model is SkillPackageVersion or getattr(model, "__name__", "") == "SkillPackageVersion":
            return self.packages.get(pk)
        return None

    def query(self, model):
        if model is SkillBinding:
            return _Query(self.bindings)
        return _Query([])


def _pkg(**overrides):
    data = {
        "id": "pkg-1",
        "tenant_id": "tenant-1",
        "source_type": "skillhub",
        "source_ref": "35316",
        "name": "oa-helper",
        "sha256": "abc",
        "created_at": datetime(2026, 12, 10),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def _binding(**overrides):
    data = {
        "tenant_id": "tenant-1",
        "agent_id": "agent-1",
        "source_type": "skillhub",
        "source_ref": "35316",
        "status": SkillBindingStatus.BOUND.value,
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_schema_accepts_package_and_tool_file():
    package = AgentConfigSkillRefConfig(
        name="oa-helper",
        description="OA",
        file_kind="package",
        package_version_id="pkg-1",
    )
    assert package.package_version_id == "pkg-1"
    assert package.file_id == ""

    tool = AgentConfigSkillRefConfig(name="legacy-skill", file_kind="tool_file", file_id="file-1")
    assert tool.file_id == "file-1"
    assert tool.package_version_id == ""


def test_schema_rejects_package_without_version_id():
    with pytest.raises(ValidationError):
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package")


def test_schema_rejects_tool_file_with_package_version_id():
    with pytest.raises(ValidationError):
        AgentConfigSkillRefConfig(
            name="oa-helper",
            file_kind="tool_file",
            file_id="file-1",
            package_version_id="pkg-1",
        )


def test_validate_install_ok():
    session = _Session(packages=[_pkg()], bindings=[_binding()])
    skills = [
        AgentConfigSkillRefConfig(
            name="oa-helper",
            file_kind="package",
            package_version_id="pkg-1",
        )
    ]
    validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)


def test_validate_install_cross_tenant_package():
    session = _Session(packages=[_pkg(tenant_id="other")], bindings=[_binding()])
    skills = [
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package", package_version_id="pkg-1")
    ]
    with pytest.raises(SkillPackageNotFoundError):
        validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)


def test_validate_install_requires_binding():
    session = _Session(packages=[_pkg()], bindings=[])
    skills = [
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package", package_version_id="pkg-1")
    ]
    with pytest.raises(SkillNotBoundError):
        validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)


def test_validate_install_requires_package_name():
    session = _Session(packages=[_pkg(name="oa-helper")], bindings=[_binding()])
    skills = [
        AgentConfigSkillRefConfig(name="renamed", file_kind="package", package_version_id="pkg-1")
    ]
    with pytest.raises(SkillInstallNameMismatchError):
        validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)


def test_validate_install_name_conflict():
    session = _Session(
        packages=[_pkg(), _pkg(id="pkg-2", source_ref="999", name="other")],
        bindings=[_binding(), _binding(source_ref="999")],
    )
    skills = [
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package", package_version_id="pkg-1"),
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package", package_version_id="pkg-2"),
    ]
    with pytest.raises(SkillNameConflictError):
        validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)


def test_validate_install_name_conflict_with_tool_file():
    session = _Session(packages=[_pkg()], bindings=[_binding()])
    skills = [
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="tool_file", file_id="f1"),
        AgentConfigSkillRefConfig(name="oa-helper", file_kind="package", package_version_id="pkg-1"),
    ]
    with pytest.raises(SkillNameConflictError):
        validate_install(session, tenant_id="tenant-1", agent_id="agent-1", skills=skills)

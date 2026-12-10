"""校验 Agent 草稿/发布中的 config_skills package 引用（阶段 3a）。

不写草稿；安装权威路径仍是 composer PUT。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from core.skill_package.errors import (
    SkillInstallNameMismatchError,
    SkillNameConflictError,
    SkillNotBoundError,
    SkillPackageNotFoundError,
)
from models.skill_package import SkillBinding, SkillBindingStatus, SkillPackageVersion


def validate_install(
    session: Any,
    *,
    tenant_id: str,
    agent_id: str,
    skills: Iterable[Any],
) -> None:
    """Validate package skills against tenant package library + this agent's bindings.

    Rules:
    - ``file_kind=package``: package_version_id must exist in tenant; agent must be
      bound to that package's ``(source_type, source_ref)``.
    - Skill ``name`` must be unique within the list (同名冲突 → ``skill_name_conflict``).
    - Package install ``name`` must equal ``SkillPackageVersion.name``
      （平台名在适配层入库；上传名来自 ``SKILL.md``）。
    - ``tool_file`` entries only participate in the name-uniqueness check here.
    """
    seen_names: set[str] = set()
    for skill in skills:
        name = _skill_name(skill)
        if not name:
            continue
        if name in seen_names:
            raise SkillNameConflictError()
        seen_names.add(name)

        if _skill_missing(skill):
            continue
        if _skill_file_kind(skill) != "package":
            continue

        package_version_id = _skill_package_version_id(skill)
        if not package_version_id:
            raise SkillPackageNotFoundError()

        package = session.get(SkillPackageVersion, package_version_id)
        if package is None or package.tenant_id != tenant_id:
            raise SkillPackageNotFoundError()
        if name != (package.name or "").strip():
            raise SkillInstallNameMismatchError()

        binding = (
            session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=package.source_type,
                source_ref=package.source_ref,
                status=SkillBindingStatus.BOUND.value,
            )
            .one_or_none()
        )
        if binding is None:
            raise SkillNotBoundError()


def _skill_name(skill: Any) -> str:
    if isinstance(skill, dict):
        return str(skill.get("name") or "").strip()
    return str(getattr(skill, "name", "") or "").strip()


def _skill_missing(skill: Any) -> bool:
    if isinstance(skill, dict):
        return bool(skill.get("is_missing"))
    return bool(getattr(skill, "is_missing", False))


def _skill_file_kind(skill: Any) -> str:
    if isinstance(skill, dict):
        return str(skill.get("file_kind") or "tool_file")
    return str(getattr(skill, "file_kind", "tool_file") or "tool_file")


def _skill_package_version_id(skill: Any) -> str:
    if isinstance(skill, dict):
        return str(skill.get("package_version_id") or "").strip()
    return str(getattr(skill, "package_version_id", "") or "").strip()

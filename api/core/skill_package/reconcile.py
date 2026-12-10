"""reconcile_skills：把已安装 package 物化到 Node workspace ``.claude/skills/``。

与 fingerprint 解耦：即使 refresh 因指纹命中跳过 recreate，仍须调用本模块。
同 ``package_version_id``（marker 一致）跳过；换 id 或移除则整目录替换/删除。
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from core.skill_package import storage as package_storage
from models.skill_package import SkillPackageVersion

logger = logging.getLogger(__name__)

SKILLS_ROOT = ".claude/skills"
PACKAGE_MARKER = ".agentforge-package-id"


class SkillWorkspacePort(Protocol):
    """Minimal Node workspace surface used by reconcile (injectable for tests)."""

    def list_entries(self, path: str) -> list[dict[str, Any]]: ...

    def read_text(self, path: str) -> str | None: ...

    def write_text(self, path: str, content: str) -> None: ...

    def upload_bytes(self, path: str, filename: str, content: bytes) -> None: ...

    def delete_directory(self, path: str, *, recursive: bool = True) -> None: ...

    def create_directory(self, path: str, *, parents: bool = True) -> None: ...


@dataclass(frozen=True)
class DesiredSkillPackage:
    name: str
    package_version_id: str


@dataclass(frozen=True)
class ReconcileResult:
    installed: list[str]
    skipped: list[str]
    removed: list[str]
    failed: list[str]


@dataclass(frozen=True)
class ResolvedSkillPackage:
    """DB-resolved package metadata (zip loaded lazily on materialize)."""

    name: str
    package_version_id: str
    storage_key: str


def desired_packages_from_config(config: Any) -> list[DesiredSkillPackage]:
    skills = _config_skills(config)
    out: list[DesiredSkillPackage] = []
    for skill in skills:
        if skill.get("is_missing"):
            continue
        if skill.get("file_kind") != "package":
            continue
        name = str(skill.get("name") or "").strip()
        package_version_id = str(skill.get("package_version_id") or "").strip()
        if not name or not package_version_id:
            continue
        out.append(DesiredSkillPackage(name=name, package_version_id=package_version_id))
    return out


def resolve_skill_packages(
    session: Any,
    *,
    tenant_id: str,
    desired: list[DesiredSkillPackage],
) -> tuple[list[ResolvedSkillPackage], list[str]]:
    """Resolve package rows for desired skills (no zip / workspace I/O).

    Returns ``(resolved, missing_names)``.
    """
    resolved: list[ResolvedSkillPackage] = []
    missing: list[str] = []
    for skill in desired:
        package = session.get(SkillPackageVersion, skill.package_version_id)
        if package is None or package.tenant_id != tenant_id:
            missing.append(skill.name)
            continue
        resolved.append(
            ResolvedSkillPackage(
                name=skill.name,
                package_version_id=skill.package_version_id,
                storage_key=package.storage_key,
            )
        )
    return resolved, missing


def reconcile_skills(
    *,
    session: Any,
    tenant_id: str,
    workspace: SkillWorkspacePort,
    desired: list[DesiredSkillPackage],
    load_package: Callable[[str], bytes] | None = None,
) -> ReconcileResult:
    """Materialize desired package skills into the instance workspace."""
    resolved, missing = resolve_skill_packages(session, tenant_id=tenant_id, desired=desired)
    result = reconcile_resolved_skills(
        workspace=workspace,
        resolved=resolved,
        load_package=load_package or package_storage.load_package,
    )
    if missing:
        failed = list(result.failed)
        failed.extend(missing)
        return ReconcileResult(
            installed=result.installed,
            skipped=result.skipped,
            removed=result.removed,
            failed=failed,
        )
    return result


def reconcile_resolved_skills(
    *,
    workspace: SkillWorkspacePort,
    resolved: list[ResolvedSkillPackage],
    load_package: Callable[[str], bytes],
) -> ReconcileResult:
    """Materialize already-resolved packages. Zip bytes load only when writing."""
    desired_by_name = {item.name: item for item in resolved}
    installed: list[str] = []
    skipped: list[str] = []
    removed: list[str] = []
    failed: list[str] = []

    existing_dirs = _list_skill_dirs(workspace)
    for name in existing_dirs:
        marker_id = _read_marker(workspace, name)
        if marker_id is None:
            # Hand-edited / unmanaged directory — leave alone.
            continue
        wanted = desired_by_name.get(name)
        if wanted is None:
            try:
                workspace.delete_directory(f"{SKILLS_ROOT}/{name}", recursive=True)
                removed.append(name)
            except Exception:
                logger.exception("failed to remove stale skill dir %s", name)
                failed.append(name)
            continue
        if marker_id == wanted.package_version_id:
            skipped.append(name)
            continue
        try:
            _materialize_one(workspace, skill=wanted, replace=True, load_package=load_package)
            installed.append(name)
        except Exception:
            logger.exception("failed to replace skill %s", name)
            failed.append(name)

    for name, skill in desired_by_name.items():
        if name in skipped or name in installed or name in failed:
            continue
        if name in existing_dirs and _read_marker(workspace, name) is None:
            # Unmanaged dir with same name — do not clobber hand edits.
            skipped.append(name)
            continue
        try:
            _materialize_one(workspace, skill=skill, replace=False, load_package=load_package)
            installed.append(name)
        except Exception:
            logger.exception("failed to install skill %s", name)
            failed.append(name)

    return ReconcileResult(installed=installed, skipped=skipped, removed=removed, failed=failed)


def _materialize_one(
    workspace: SkillWorkspacePort,
    *,
    skill: ResolvedSkillPackage,
    replace: bool,
    load_package: Callable[[str], bytes],
) -> None:
    root = f"{SKILLS_ROOT}/{skill.name}"
    if replace:
        _delete_skill_dir(workspace, root, missing_ok=True)

    zip_bytes = load_package(skill.storage_key)
    workspace.create_directory(root, parents=True)
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                rel = info.filename.replace("\\", "/").lstrip("/")
                if not rel or ".." in rel.split("/"):
                    continue
                # Canonical zip is ``<skill_dirname>/...``; strip that top folder when present.
                parts = rel.split("/")
                if len(parts) > 1:
                    # Importer stores as ``<dirname>/SKILL.md``; dirname may differ from config name.
                    rel_inside = "/".join(parts[1:])
                else:
                    rel_inside = rel
                if not rel_inside or ".." in rel_inside.split("/"):
                    continue
                target = f"{root}/{rel_inside}"
                parent = "/".join(target.split("/")[:-1])
                if parent and parent != root:
                    workspace.create_directory(parent, parents=True)
                data = zf.read(info)
                filename = target.rsplit("/", 1)[-1]
                workspace.upload_bytes(target, filename, data)

        workspace.write_text(f"{root}/{PACKAGE_MARKER}", skill.package_version_id)
    except Exception:
        # Partial dirs without a marker look "unmanaged" and would be skipped forever.
        _delete_skill_dir(workspace, root, missing_ok=True)
        raise


def _delete_skill_dir(workspace: SkillWorkspacePort, root: str, *, missing_ok: bool) -> None:
    try:
        workspace.delete_directory(root, recursive=True)
    except FileNotFoundError:
        if not missing_ok:
            raise
    except Exception as exc:
        if not missing_ok:
            raise
        # Soft-ignore only when the directory is already gone (Node may wrap 404).
        parent = "/".join(root.split("/")[:-1]) or "."
        name = root.rsplit("/", 1)[-1]
        try:
            names = {entry.get("name") for entry in workspace.list_entries(parent)}
        except Exception:
            raise exc from None
        if name in names:
            raise


def _list_skill_dirs(workspace: SkillWorkspacePort) -> list[str]:
    try:
        entries = workspace.list_entries(SKILLS_ROOT)
    except Exception:
        # Root may not exist yet.
        return []
    names: list[str] = []
    for entry in entries:
        kind = entry.get("kind") or entry.get("type")
        name = entry.get("name") or ""
        if not name or name.startswith("."):
            continue
        if kind in {"directory", "dir", "Directory"} or entry.get("is_dir"):
            names.append(name)
            continue
        path = entry.get("path", "")
        if kind is None and path.endswith(name) and entry.get("size") is None:
            names.append(name)
    return names


def _read_marker(workspace: SkillWorkspacePort, name: str) -> str | None:
    try:
        text = workspace.read_text(f"{SKILLS_ROOT}/{name}/{PACKAGE_MARKER}")
    except Exception:
        return None
    if text is None:
        return None
    value = text.strip()
    return value or None


def _config_skills(config: Any) -> list[dict[str, Any]]:
    if config is None:
        return []
    if hasattr(config, "config_skills"):
        raw = config.config_skills or []
        out: list[dict[str, Any]] = []
        for item in raw:
            if hasattr(item, "model_dump"):
                out.append(item.model_dump(mode="json"))
            elif isinstance(item, dict):
                out.append(item)
        return out
    if isinstance(config, dict):
        raw = config.get("config_skills") or []
        return [item for item in raw if isinstance(item, dict)]
    return []

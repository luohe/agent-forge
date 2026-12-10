"""SkillHub ZIP：剥 ``skills-{id}-v{ver}/`` 外壳，校验单 Skill。"""

from __future__ import annotations

import re

from core.skill_package.adapters.base import NormalizedSkillZip
from core.skill_package.errors import SkillPackageInvalidError, SkillPackageMultiSkillError
from core.skill_package.zip_safety import normalize_member_name, open_safe_zip, read_member_capped

_SHELL_RE = re.compile(r"^skills-\d+-v[^/]+$", re.IGNORECASE)


class SkillHubAdapter:
    def normalize(self, zip_bytes: bytes) -> NormalizedSkillZip:
        with open_safe_zip(zip_bytes) as zf:
            file_infos = [info for info in zf.infolist() if not info.is_dir()]
            names = [normalize_member_name(info.filename) for info in file_infos]
            names = [n for n in names if n]
            if not names:
                raise SkillPackageInvalidError("ZIP has no files")

            stripped_names = _strip_common_shell(names)
            skill_roots = _discover_skill_roots(stripped_names)
            if len(skill_roots) == 0:
                raise SkillPackageInvalidError("ZIP has no SKILL.md")
            if len(skill_roots) > 1:
                raise SkillPackageMultiSkillError(
                    f"ZIP contains multiple Skills: {', '.join(sorted(skill_roots))}"
                )

            root = skill_roots[0]
            files: dict[str, bytes] = {}
            total = 0
            for info in file_infos:
                original = normalize_member_name(info.filename)
                if not original:
                    continue
                rel = _strip_common_shell([original])[0]
                rel_path = _relative_to_root(rel, root)
                if rel_path is None:
                    continue
                if not rel_path or ".." in rel_path.split("/"):
                    if rel_path == "":
                        continue
                    raise SkillPackageInvalidError(f"Unsafe path after normalize: {rel_path}")
                data = read_member_capped(zf, info, total_so_far=total)
                total += len(data)
                files[rel_path] = data

            if not _has_skill_md(files):
                raise SkillPackageInvalidError("Normalized ZIP missing SKILL.md")
            dirname = root if root != "." else "skill"
            return NormalizedSkillZip(files=files, skill_dirname=dirname)


def _strip_common_shell(names: list[str]) -> list[str]:
    tops = {n.split("/", 1)[0] for n in names if n}
    if len(tops) != 1:
        return names
    top = next(iter(tops))
    if not _SHELL_RE.match(top):
        return names
    out: list[str] = []
    for name in names:
        if "/" not in name:
            continue
        out.append(name.split("/", 1)[1])
    return out or names


def _discover_skill_roots(names: list[str]) -> list[str]:
    roots: set[str] = set()
    for name in names:
        lower = name.lower()
        if lower == "skill.md":
            roots.add(".")
            continue
        if lower.endswith("/skill.md"):
            roots.add(name.rsplit("/", 1)[0])
    return sorted(roots)


def _relative_to_root(rel: str, root: str) -> str | None:
    if root == ".":
        return rel
    if rel == root:
        return ""
    prefix = root + "/"
    if rel.startswith(prefix):
        return rel[len(prefix) :]
    return None


def _has_skill_md(files: dict[str, bytes]) -> bool:
    return any(name.lower() == "skill.md" for name in files)

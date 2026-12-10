"""解析 SKILL.md frontmatter（name / description / version）。"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml

from .errors import SkillPackageInvalidError

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


@dataclass(frozen=True)
class SkillMdMeta:
    name: str
    description: str
    body: str
    warnings: list[str]
    version: str | None = None


def parse_skill_md(text: str, *, fallback_name: str | None = None) -> SkillMdMeta:
    if not text or not text.strip():
        raise SkillPackageInvalidError("SKILL.md is empty")

    match = _FRONTMATTER_RE.match(text)
    meta: dict = {}
    body = text
    if match:
        try:
            loaded = yaml.safe_load(match.group(1)) or {}
        except yaml.YAMLError as exc:
            raise SkillPackageInvalidError("SKILL.md frontmatter is not valid YAML") from exc
        if not isinstance(loaded, dict):
            raise SkillPackageInvalidError("SKILL.md frontmatter must be a mapping")
        meta = loaded
        body = text[match.end() :]

    name = str(meta.get("name") or "").strip() or (fallback_name or "").strip()
    description = str(meta.get("description") or "").strip()
    version_raw = meta.get("version")
    version = str(version_raw).strip() if version_raw is not None and str(version_raw).strip() else None
    if not name:
        raise SkillPackageInvalidError("SKILL.md requires name")
    if not description:
        # Official Claude Code allows omitting description; V1 package import requires it.
        raise SkillPackageInvalidError("SKILL.md requires description")

    warnings: list[str] = []
    lowered = text.lower()
    if "agui" in lowered or "allowed-tools" in lowered:
        warnings.append("SKILL.md declares tools or AGUI-related fields; review before production use")

    return SkillMdMeta(
        name=name,
        description=description,
        body=body,
        warnings=warnings,
        version=version,
    )

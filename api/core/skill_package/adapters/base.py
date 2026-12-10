"""SourceAdapter：把来源 ZIP 规范成「单 Skill 根目录」视图。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class NormalizedSkillZip:
    """规范化后的 Skill 包。

    ``files`` 键为相对 Skill 根的 POSIX 路径（含 ``SKILL.md``），值为文件字节。
    """

    files: dict[str, bytes]
    skill_dirname: str


class SourceAdapter(Protocol):
    def normalize(self, zip_bytes: bytes) -> NormalizedSkillZip: ...

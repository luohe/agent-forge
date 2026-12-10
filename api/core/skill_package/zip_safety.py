"""ZIP 安全限制：成员数、单文件/总大小、路径穿越。

解压大小按**实际读出字节**校验（不单信中央目录声明的 file_size）。
"""

from __future__ import annotations

import io
import re
import zipfile

from .errors import SkillPackageInvalidError

_MAX_MEMBERS = 500
_MAX_MEMBER_SIZE = 8 * 1024 * 1024
_MAX_TOTAL_SIZE = 64 * 1024 * 1024
_MAX_ZIP_BYTES = 64 * 1024 * 1024


def open_safe_zip(data: bytes) -> zipfile.ZipFile:
    if len(data) > _MAX_ZIP_BYTES:
        raise SkillPackageInvalidError("ZIP exceeds size limit")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise SkillPackageInvalidError("Not a valid ZIP") from exc
    _validate_member_paths(zf)
    return zf


def _validate_member_paths(zf: zipfile.ZipFile) -> None:
    infos = zf.infolist()
    if len(infos) > _MAX_MEMBERS:
        raise SkillPackageInvalidError("ZIP has too many members")
    for info in infos:
        name = info.filename
        if name.startswith("/") or name.startswith("\\") or ".." in re.split(r"[/\\]", name):
            raise SkillPackageInvalidError(f"Unsafe ZIP path: {name}")


def read_member_capped(zf: zipfile.ZipFile, info: zipfile.ZipInfo, *, total_so_far: int = 0) -> bytes:
    """Read one member with per-member and running-total uncompressed caps."""
    if info.is_dir():
        return b""
    # Prefer declared size as a fast reject; still verify actual length below.
    if info.file_size > _MAX_MEMBER_SIZE:
        raise SkillPackageInvalidError(f"ZIP member too large: {info.filename}")
    if total_so_far + max(info.file_size, 0) > _MAX_TOTAL_SIZE:
        raise SkillPackageInvalidError("ZIP uncompressed size too large")
    try:
        data = zf.open(info).read(_MAX_MEMBER_SIZE + 1)
    except (RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        raise SkillPackageInvalidError(f"Failed to read ZIP member: {info.filename}") from exc
    if len(data) > _MAX_MEMBER_SIZE:
        raise SkillPackageInvalidError(f"ZIP member too large: {info.filename}")
    if total_so_far + len(data) > _MAX_TOTAL_SIZE:
        raise SkillPackageInvalidError("ZIP uncompressed size too large")
    return data


def normalize_member_name(name: str) -> str:
    return name.replace("\\", "/").lstrip("./")

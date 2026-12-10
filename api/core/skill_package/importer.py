"""PackageImporter：校验 ZIP → 规范化 → 按 source+sha256 幂等入库。

同 tenant 同内容跨 source：复用 ``storage_key``，各写一条元数据（binding 的
synced_versions 按 source 聚合才不会空洞）。
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError

from core.skill_package import storage as package_storage
from core.skill_package.adapters.base import NormalizedSkillZip, SourceAdapter
from core.skill_package.adapters.skillhub import SkillHubAdapter
from core.skill_package.errors import SkillPackageInvalidError
from core.skill_package.skill_md import SkillMdMeta, parse_skill_md
from models.skill_package import SkillPackageSourceType, SkillPackageVersion


@dataclass(frozen=True)
class ImportSourceMeta:
    source_type: str
    source_ref: str
    source_version: str | None = None


@dataclass(frozen=True)
class ImportResult:
    package: SkillPackageVersion
    created: bool
    normalized: NormalizedSkillZip


class PackageImporter:
    """``db`` 由调用方注入（service 不直接 import db）。"""

    def __init__(self, db: Any, *, adapter: SourceAdapter | None = None) -> None:
        self._db = db
        self._adapter = adapter or SkillHubAdapter()

    @property
    def session(self):
        return self._db.session

    def inspect_zip(self, zip_bytes: bytes) -> tuple[SkillMdMeta, str, NormalizedSkillZip]:
        """Parse SKILL.md and content digest without writing to storage."""
        if not zip_bytes:
            raise SkillPackageInvalidError("ZIP file is required")
        normalized = self._adapter.normalize(zip_bytes)
        skill_md_bytes = _read_skill_md(normalized.files)
        meta = parse_skill_md(
            skill_md_bytes.decode("utf-8", errors="replace"),
            fallback_name=normalized.skill_dirname,
        )
        canonical = _build_canonical_zip(normalized)
        digest = hashlib.sha256(canonical).hexdigest()
        return meta, digest, normalized

    def import_zip(
        self,
        *,
        tenant_id: str,
        zip_bytes: bytes,
        source: ImportSourceMeta,
        imported_by: str | None = None,
    ) -> ImportResult:
        meta, digest, normalized = self.inspect_zip(zip_bytes)
        resolved_version = (source.source_version or "").strip() or (meta.version or "").strip() or None
        if source.source_type == SkillPackageSourceType.UPLOAD.value and not resolved_version:
            raise SkillPackageInvalidError("SKILL.md requires version")
        skill_md_bytes = _read_skill_md(normalized.files)
        # Persist a canonical single-skill zip (no SkillHub shell) for materialize.
        canonical = _build_canonical_zip(normalized)

        existing = self._find_by_source_sha(
            tenant_id=tenant_id,
            source_type=source.source_type,
            source_ref=source.source_ref,
            sha256=digest,
        )
        if existing is not None:
            return ImportResult(package=existing, created=False, normalized=normalized)

        excerpt = skill_md_bytes.decode("utf-8", errors="replace")
        if len(excerpt) > 4000:
            excerpt = excerpt[:4000]

        reused = (
            self.session.query(SkillPackageVersion)
            .filter_by(tenant_id=tenant_id, sha256=digest)
            .order_by(SkillPackageVersion.created_at.asc())
            .first()
        )

        package = SkillPackageVersion(
            tenant_id=tenant_id,
            source_type=source.source_type,
            source_ref=source.source_ref,
            name=meta.name,
            storage_key="",  # filled below
            size=len(canonical) if reused is None else reused.size,
            sha256=digest,
            source_version=resolved_version,
            description=meta.description,
            skill_md_excerpt=excerpt,
            warnings=list(meta.warnings),
            imported_by=imported_by,
        )

        new_storage_key: str | None = None
        if reused is not None:
            package.storage_key = reused.storage_key
        else:
            package.storage_key = package_storage.save_package(tenant_id, package.id, canonical)
            new_storage_key = package.storage_key

        try:
            # SAVEPOINT：冲突只回滚本插入，不影响外层已加载的 binding 等对象。
            with self.session.begin_nested():
                self.session.add(package)
                self.session.flush()
        except IntegrityError:
            if new_storage_key:
                package_storage.delete_package(new_storage_key)
            raced = self._find_by_source_sha(
                tenant_id=tenant_id,
                source_type=source.source_type,
                source_ref=source.source_ref,
                sha256=digest,
            )
            if raced is not None:
                return ImportResult(package=raced, created=False, normalized=normalized)
            raise

        return ImportResult(package=package, created=True, normalized=normalized)

    def _find_by_source_sha(
        self,
        *,
        tenant_id: str,
        source_type: str,
        source_ref: str,
        sha256: str,
    ) -> SkillPackageVersion | None:
        return (
            self.session.query(SkillPackageVersion)
            .filter_by(
                tenant_id=tenant_id,
                source_type=source_type,
                source_ref=source_ref,
                sha256=sha256,
            )
            .one_or_none()
        )


def _read_skill_md(files: dict[str, bytes]) -> bytes:
    for key, value in files.items():
        if key.lower() == "skill.md":
            return value
    raise SkillPackageInvalidError("SKILL.md not found")


def _build_canonical_zip(normalized: NormalizedSkillZip) -> bytes:
    buffer = io.BytesIO()
    root = normalized.skill_dirname.strip("/") or "skill"
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, data in sorted(normalized.files.items()):
            zf.writestr(f"{root}/{rel_path}", data)
    return buffer.getvalue()

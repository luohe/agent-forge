"""Skill 包绑定 / 同步 / 解绑 / 上传编排（阶段 2）。

安装写草稿不在本模块；见 composer + validate_install（阶段 3a）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from core.skill_package import storage as package_storage
from core.skill_package.errors import (
    SkillAgentNotFoundError,
    SkillBindFailedError,
    SkillNotBoundError,
    SkillPackageInvalidError,
    SkillPackageInUseError,
    SkillPackageMultiSkillError,
    SkillPackageNotFoundError,
    SkillPackageVersionExistsError,
    SkillSyncFailedError,
    SkillUnbindInUseError,
)
from core.skill_package.importer import ImportSourceMeta, PackageImporter
from libs.datetime_utils import naive_utc_now
from models.agent import Agent, AgentConfigDraft, AgentConfigDraftType, AgentConfigSnapshot
from models.skill_package import SkillBinding, SkillBindingStatus, SkillPackageSourceType, SkillPackageVersion


@dataclass(frozen=True)
class _SessionDb:
    session: Any


class SkillPackageService:
    def __init__(self, session: Any):
        self._session = session
        self._importer = PackageImporter(_SessionDb(session))

    # ───────── 查询 ─────────

    def list_bindings(self, *, tenant_id: str, agent_id: str) -> list[dict[str, Any]]:
        self._require_agent(tenant_id, agent_id)
        rows = (
            self._session.query(SkillBinding)
            .filter_by(tenant_id=tenant_id, agent_id=agent_id, status=SkillBindingStatus.BOUND.value)
            .order_by(SkillBinding.bound_at.desc())
            .all()
        )
        synced_map = self._synced_versions_bulk(
            tenant_id=tenant_id,
            sources=[(row.source_type, row.source_ref) for row in rows],
        )
        return [self._binding_dict(row, synced=synced_map.get((row.source_type, row.source_ref), [])) for row in rows]

    def get_package(self, *, tenant_id: str, package_version_id: str) -> dict[str, Any]:
        package = self._get_package(tenant_id, package_version_id)
        return self._package_dict(package, include_skill_md=True)

    def list_packages(
        self,
        *,
        tenant_id: str,
        source_type: str | None = None,
        unbound_for_agent: str | None = None,
    ) -> list[dict[str, Any]]:
        query = self._session.query(SkillPackageVersion).filter_by(tenant_id=tenant_id)
        if source_type:
            query = query.filter_by(source_type=source_type)
        rows = query.order_by(
            SkillPackageVersion.created_at.desc(),
            SkillPackageVersion.id.desc(),
        ).all()

        if unbound_for_agent:
            bound_refs = {
                (row.source_type, row.source_ref)
                for row in self._session.query(SkillBinding)
                .filter_by(
                    tenant_id=tenant_id,
                    agent_id=unbound_for_agent,
                    status=SkillBindingStatus.BOUND.value,
                )
                .all()
            }
            # 「我的 Skill」按 source 去重：同一 upload ref 多版本只展示最新一条。
            # rows 已按 created_at/id 降序，首次命中即为最新（避免同秒 > 比较丢新版）。
            latest_by_ref: dict[tuple[str, str], SkillPackageVersion] = {}
            for package in rows:
                key = (package.source_type, package.source_ref)
                if key in bound_refs or key in latest_by_ref:
                    continue
                latest_by_ref[key] = package
            rows = list(latest_by_ref.values())

        return [self._package_dict(package) for package in rows]

    # ───────── 写 ─────────

    def bind(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        account_id: str | None,
        source_type: str,
        source_ref: str,
        remote_versions: list[str],
        zip_bytes: bytes | None,
        source_version: str | None = None,
        skill_name: str | None = None,
        title: str | None = None,
        author: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        self._require_agent(tenant_id, agent_id)
        versions = [str(item) for item in remote_versions if str(item)]
        package: SkillPackageVersion | None = None

        if zip_bytes:
            version = (source_version or "").strip()
            expected_name = (skill_name or "").strip()
            if source_type != SkillPackageSourceType.UPLOAD.value:
                # 平台适配层在对接时确定版本与规范名；缺失即失败，不用 remote_versions[0] 猜测。
                if not version:
                    raise SkillBindFailedError("source_version is required")
                if not expected_name:
                    raise SkillBindFailedError("skill_name is required")
            try:
                result = self._importer.import_zip(
                    tenant_id=tenant_id,
                    zip_bytes=zip_bytes,
                    source=ImportSourceMeta(
                        source_type=source_type,
                        source_ref=source_ref,
                        source_version=version or None,
                    ),
                    imported_by=account_id,
                )
            except (SkillPackageInvalidError, SkillPackageNotFoundError, SkillPackageMultiSkillError):
                raise
            except Exception as exc:
                raise SkillBindFailedError(str(exc) or "Failed to import skill package") from exc
            if expected_name and result.package.name != expected_name:
                raise SkillBindFailedError("SKILL.md name does not match platform skill name")
            if version and version not in versions:
                versions.append(version)
            if not versions and version:
                versions = [version]
            package = result.package
        else:
            # 解绑后再绑：租户包库已有该 source 的包时可免 ZIP。
            package = self._latest_package(tenant_id, source_type, source_ref)
            if package is None:
                raise SkillBindFailedError("ZIP file is required for bind")
            if source_type == SkillPackageSourceType.UPLOAD.value:
                # 本地包库按 source 聚合全量版本；前端可能只带了当前卡片上的一个 version。
                versions = self._remote_versions_for_source(
                    tenant_id=tenant_id,
                    source_type=source_type,
                    source_ref=source_ref,
                    head=versions[0] if versions else None,
                )
            elif not versions:
                versions = [
                    item.source_version or _short_hash(item.sha256)
                    for item in self._packages_for_source(tenant_id, source_type, source_ref)
                ]

        binding = self._upsert_binding(
            tenant_id=tenant_id,
            agent_id=agent_id,
            account_id=account_id,
            source_type=source_type,
            source_ref=source_ref,
            remote_versions=versions,
            title=title or (package.name if package else None),
            author=author,
            description=description if description is not None else (package.description if package else None),
        )
        self._session.commit()
        return self._binding_dict(binding)

    def sync(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        account_id: str | None,
        source_type: str,
        source_ref: str,
        source_version: str,
        zip_bytes: bytes | None,
        skill_name: str | None = None,
    ) -> dict[str, Any]:
        self._require_agent(tenant_id, agent_id)
        binding = self._get_binding(tenant_id, agent_id, source_type, source_ref)
        if not zip_bytes:
            raise SkillSyncFailedError("ZIP file is required for sync")
        if not source_version:
            raise SkillSyncFailedError("source_version is required")
        expected_name = (skill_name or "").strip()
        if source_type != SkillPackageSourceType.UPLOAD.value and not expected_name:
            raise SkillSyncFailedError("skill_name is required")
        try:
            result = self._importer.import_zip(
                tenant_id=tenant_id,
                zip_bytes=zip_bytes,
                source=ImportSourceMeta(
                    source_type=source_type,
                    source_ref=source_ref,
                    source_version=source_version,
                ),
                imported_by=account_id,
            )
        except (SkillPackageInvalidError, SkillPackageNotFoundError, SkillPackageMultiSkillError):
            raise
        except Exception as exc:
            raise SkillSyncFailedError(str(exc) or "Failed to sync skill package") from exc
        if expected_name and result.package.name != expected_name:
            raise SkillSyncFailedError("SKILL.md name does not match platform skill name")

        versions = list(binding.remote_versions or [])
        if source_version not in versions:
            versions.append(source_version)
            binding.remote_versions = versions
        binding.updated_at = naive_utc_now()
        self._session.commit()
        return self._package_dict(result.package)

    def unbind(self, *, tenant_id: str, agent_id: str, source_type: str, source_ref: str) -> None:
        self._require_agent(tenant_id, agent_id)
        binding = self._get_binding(tenant_id, agent_id, source_type, source_ref)
        if self._agent_installs_source(
            tenant_id=tenant_id, agent_id=agent_id, source_type=source_type, source_ref=source_ref
        ):
            raise SkillUnbindInUseError()
        self._session.delete(binding)
        self._session.commit()

    def delete_upload_package(self, *, tenant_id: str, package_version_id: str) -> None:
        """删除本地上传 source 下的全部包版本。仍有绑定或安装时拒绝。"""
        package = self._get_package(tenant_id, package_version_id)
        if package.source_type != SkillPackageSourceType.UPLOAD.value:
            raise SkillPackageInvalidError("Only local upload packages can be deleted")

        source_type = package.source_type
        source_ref = package.source_ref
        packages = self._packages_for_source(tenant_id, source_type, source_ref)
        if not packages:
            raise SkillPackageNotFoundError()

        bound = (
            self._session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                source_type=source_type,
                source_ref=source_ref,
                status=SkillBindingStatus.BOUND.value,
            )
            .all()
        )
        if bound:
            raise SkillPackageInUseError()

        if self._tenant_installs_source(
            tenant_id=tenant_id, source_type=source_type, source_ref=source_ref
        ):
            raise SkillPackageInUseError()

        storage_keys = {item.storage_key for item in packages if item.storage_key}
        for item in packages:
            self._session.delete(item)
        self._session.flush()

        for key in storage_keys:
            still_used = (
                self._session.query(SkillPackageVersion)
                .filter_by(tenant_id=tenant_id, storage_key=key)
                .one_or_none()
            )
            if still_used is None:
                package_storage.delete_package(key)

        self._session.commit()

    def upload_and_bind(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        account_id: str | None,
        zip_bytes: bytes,
        title: str | None = None,
        author: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        self._require_agent(tenant_id, agent_id)
        if not zip_bytes:
            raise SkillPackageInvalidError("ZIP file is required")

        try:
            meta, digest, _normalized = self._importer.inspect_zip(zip_bytes)
        except (SkillPackageInvalidError, SkillPackageMultiSkillError):
            raise
        except Exception as exc:
            raise SkillPackageInvalidError(str(exc) or "Invalid upload") from exc

        source_version = (meta.version or "").strip()
        if not source_version:
            raise SkillPackageInvalidError("SKILL.md requires version")

        source_type = SkillPackageSourceType.UPLOAD.value
        source_ref = self._resolve_upload_source_ref(
            tenant_id=tenant_id,
            agent_id=agent_id,
            skill_name=meta.name,
        ) or f"up_{uuid4().hex[:16]}"

        existing_version = (
            self._session.query(SkillPackageVersion)
            .filter_by(
                tenant_id=tenant_id,
                source_type=source_type,
                source_ref=source_ref,
                source_version=source_version,
            )
            .one_or_none()
        )
        if existing_version is not None and existing_version.sha256 != digest:
            raise SkillPackageVersionExistsError()

        try:
            result = self._importer.import_zip(
                tenant_id=tenant_id,
                zip_bytes=zip_bytes,
                source=ImportSourceMeta(
                    source_type=source_type,
                    source_ref=source_ref,
                    source_version=source_version,
                ),
                imported_by=account_id,
            )
        except (SkillPackageInvalidError, SkillPackageMultiSkillError, SkillPackageVersionExistsError):
            raise
        except Exception as exc:
            raise SkillPackageInvalidError(str(exc) or "Invalid upload") from exc

        source_ref = result.package.source_ref
        uploaded_label = (result.package.source_version or "").strip() or _short_hash(
            result.package.sha256
        )
        remote_versions = self._remote_versions_for_source(
            tenant_id=tenant_id,
            source_type=source_type,
            source_ref=source_ref,
            head=uploaded_label,
        )

        # 上传只入库；已绑定同 source 时刷新版本清单，不新建绑定。
        binding = (
            self._session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=source_type,
                source_ref=source_ref,
                status=SkillBindingStatus.BOUND.value,
            )
            .one_or_none()
        )
        binding_dict: dict[str, Any] | None = None
        if binding is not None:
            binding.remote_versions = remote_versions
            binding.updated_at = naive_utc_now()
            if title is not None:
                binding.title = title
            elif result.package.name:
                binding.title = result.package.name
            if author is not None:
                binding.author = author
            if description is not None:
                binding.description = description
            elif result.package.description:
                binding.description = result.package.description
            binding_dict = self._binding_dict(binding)

        self._session.commit()
        return {
            "binding": binding_dict,
            "package_version": self._package_dict(result.package),
        }

    # ───────── 内部 ─────────

    def _require_agent(self, tenant_id: str, agent_id: str) -> Agent:
        agent = self._session.get(Agent, agent_id)
        if agent is None or agent.tenant_id != tenant_id:
            raise SkillAgentNotFoundError()
        return agent

    def _packages_for_source(
        self, tenant_id: str, source_type: str, source_ref: str
    ) -> list[SkillPackageVersion]:
        return (
            self._session.query(SkillPackageVersion)
            .filter_by(tenant_id=tenant_id, source_type=source_type, source_ref=source_ref)
            # id 作为同秒 created_at 的稳定次序，避免 latest 偶发落到旧版。
            .order_by(SkillPackageVersion.created_at.desc(), SkillPackageVersion.id.desc())
            .all()
        )

    def _remote_versions_for_source(
        self, *, tenant_id: str, source_type: str, source_ref: str, head: str | None = None
    ) -> list[str]:
        versions: list[str] = []
        for package in self._packages_for_source(tenant_id, source_type, source_ref):
            label = (package.source_version or "").strip() or _short_hash(package.sha256)
            if label and label not in versions:
                versions.append(label)
        head_label = (head or "").strip()
        if head_label:
            versions = [head_label] + [item for item in versions if item != head_label]
        return versions

    def _resolve_upload_source_ref(
        self, *, tenant_id: str, agent_id: str, skill_name: str
    ) -> str | None:
        """Reuse the upload source that already owns this skill name."""
        bindings = (
            self._session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=SkillPackageSourceType.UPLOAD.value,
            )
            .all()
        )
        for binding in bindings:
            for package in self._packages_for_source(
                tenant_id, binding.source_type, binding.source_ref
            ):
                if package.name == skill_name:
                    return binding.source_ref

        package = (
            self._session.query(SkillPackageVersion)
            .filter_by(
                tenant_id=tenant_id,
                source_type=SkillPackageSourceType.UPLOAD.value,
                name=skill_name,
            )
            .order_by(SkillPackageVersion.created_at.desc())
            .first()
        )
        return package.source_ref if package is not None else None

    def _latest_package(
        self, tenant_id: str, source_type: str, source_ref: str
    ) -> SkillPackageVersion | None:
        packages = self._packages_for_source(tenant_id, source_type, source_ref)
        return packages[0] if packages else None

    def _upsert_binding(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        account_id: str | None,
        source_type: str,
        source_ref: str,
        remote_versions: list[str],
        title: str | None,
        author: str | None,
        description: str | None,
    ) -> SkillBinding:
        binding = (
            self._session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=source_type,
                source_ref=source_ref,
            )
            .one_or_none()
        )
        if binding is None:
            binding = SkillBinding(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=source_type,
                source_ref=source_ref,
                remote_versions=remote_versions,
                title=title,
                author=author,
                description=description,
                status=SkillBindingStatus.BOUND.value,
                bound_by=account_id,
            )
            self._session.add(binding)
            return binding

        binding.remote_versions = remote_versions
        binding.status = SkillBindingStatus.BOUND.value
        binding.bound_by = account_id
        binding.updated_at = naive_utc_now()
        if title is not None:
            binding.title = title
        if author is not None:
            binding.author = author
        if description is not None:
            binding.description = description
        return binding

    def _get_binding(self, tenant_id: str, agent_id: str, source_type: str, source_ref: str) -> SkillBinding:
        binding = (
            self._session.query(SkillBinding)
            .filter_by(
                tenant_id=tenant_id,
                agent_id=agent_id,
                source_type=source_type,
                source_ref=source_ref,
                status=SkillBindingStatus.BOUND.value,
            )
            .one_or_none()
        )
        if binding is None:
            raise SkillNotBoundError()
        return binding

    def _get_package(self, tenant_id: str, package_version_id: str) -> SkillPackageVersion:
        package = self._session.get(SkillPackageVersion, package_version_id)
        if package is None or package.tenant_id != tenant_id:
            raise SkillPackageNotFoundError()
        return package

    def _synced_versions_bulk(
        self,
        *,
        tenant_id: str,
        sources: list[tuple[str, str]],
    ) -> dict[tuple[str, str], list[dict[str, Any]]]:
        if not sources:
            return {}
        wanted = set(sources)
        source_types = list({kind for kind, _ref in wanted})
        source_refs = list({ref for _kind, ref in wanted})
        packages = (
            self._session.query(SkillPackageVersion)
            .filter(
                SkillPackageVersion.tenant_id == tenant_id,
                SkillPackageVersion.source_type.in_(source_types),
                SkillPackageVersion.source_ref.in_(source_refs),
            )
            .order_by(SkillPackageVersion.created_at.desc())
            .all()
        )
        out: dict[tuple[str, str], list[dict[str, Any]]] = {key: [] for key in wanted}
        for package in packages:
            key = (package.source_type, package.source_ref)
            if key not in wanted:
                continue
            out[key].append(
                {
                    "source_version": package.source_version or _short_hash(package.sha256),
                    "package_version_id": package.id,
                    "sha256": package.sha256,
                    "name": package.name,
                    "skill_md": package.skill_md_excerpt or "",
                }
            )
        return out

    def _synced_versions(self, *, tenant_id: str, source_type: str, source_ref: str) -> list[dict[str, Any]]:
        return self._synced_versions_bulk(tenant_id=tenant_id, sources=[(source_type, source_ref)]).get(
            (source_type, source_ref), []
        )

    def _binding_dict(
        self,
        binding: SkillBinding,
        *,
        synced: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        remote_versions = [str(item) for item in (binding.remote_versions or [])]
        if synced is None:
            synced = self._synced_versions(
                tenant_id=binding.tenant_id,
                source_type=binding.source_type,
                source_ref=binding.source_ref,
            )
        latest = remote_versions[0] if remote_versions else (synced[0]["source_version"] if synced else None)
        return {
            "source_type": binding.source_type,
            "source_ref": binding.source_ref,
            "title": binding.title or (synced[0]["name"] if synced else binding.source_ref),
            "author": binding.author or "",
            "description": binding.description or "",
            "remote_versions": remote_versions,
            "latest_version": latest,
            "synced_versions": synced,
            "bound_at": binding.bound_at.isoformat() if binding.bound_at else None,
            "agent_id": binding.agent_id,
        }

    def _package_dict(self, package: SkillPackageVersion, *, include_skill_md: bool = False) -> dict[str, Any]:
        data = {
            "id": package.id,
            "source_type": package.source_type,
            "source_ref": package.source_ref,
            "source_version": package.source_version or _short_hash(package.sha256),
            "name": package.name,
            "description": package.description,
            "sha256": package.sha256,
            "size": package.size,
            "warnings": package.warnings or [],
            "created_at": package.created_at.isoformat() if package.created_at else None,
        }
        if include_skill_md:
            data["skill_md"] = package.skill_md_excerpt or ""
        return data

    def _load_shared_draft(self, *, tenant_id: str, agent_id: str) -> AgentConfigDraft | None:
        """Workspace-shared composer draft（避免 core → services 反向依赖）。"""
        return self._session.scalar(
            select(AgentConfigDraft).where(
                AgentConfigDraft.tenant_id == tenant_id,
                AgentConfigDraft.agent_id == agent_id,
                AgentConfigDraft.draft_type == AgentConfigDraftType.DRAFT,
                AgentConfigDraft.account_id.is_(None),
                AgentConfigDraft.draft_owner_key == "",
            )
        )

    def _agent_installs_source(
        self,
        *,
        tenant_id: str,
        agent_id: str,
        source_type: str,
        source_ref: str,
    ) -> bool:
        """True when draft or published config_skills still reference this source via package."""
        agent = self._session.get(Agent, agent_id)
        if agent is None or agent.tenant_id != tenant_id:
            return False

        configs: list[Any] = []
        draft = self._load_shared_draft(tenant_id=tenant_id, agent_id=agent_id)
        if draft is not None:
            configs.append(draft.config_snapshot_dict)
        if agent.active_config_snapshot_id:
            snapshot = self._session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
            if snapshot is not None and snapshot.tenant_id == tenant_id and snapshot.agent_id == agent_id:
                configs.append(snapshot.config_snapshot_dict)

        return _configs_install_source(
            configs=configs,
            session=self._session,
            tenant_id=tenant_id,
            source_type=source_type,
            source_ref=source_ref,
        )

    def _tenant_installs_source(
        self,
        *,
        tenant_id: str,
        source_type: str,
        source_ref: str,
    ) -> bool:
        """True when any agent draft/published config in the tenant still installs this source."""
        agents = self._session.query(Agent).filter_by(tenant_id=tenant_id).all()
        for agent in agents:
            if self._agent_installs_source(
                tenant_id=tenant_id,
                agent_id=agent.id,
                source_type=source_type,
                source_ref=source_ref,
            ):
                return True
        return False


def _configs_install_source(
    *,
    configs: list[Any],
    session: Any,
    tenant_id: str,
    source_type: str,
    source_ref: str,
) -> bool:
    for config in configs:
        skills = _config_skills(config)
        for skill in skills:
            if skill.get("file_kind") != "package":
                continue
            package_version_id = skill.get("package_version_id") or ""
            if not package_version_id:
                continue
            package = session.get(SkillPackageVersion, package_version_id)
            if (
                package is not None
                and package.tenant_id == tenant_id
                and package.source_type == source_type
                and package.source_ref == source_ref
            ):
                return True
    return False


def _config_skills(config: Any) -> list[dict[str, Any]]:
    if not config:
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
    if isinstance(config, str):
        try:
            parsed = json.loads(config)
        except json.JSONDecodeError:
            return []
        return _config_skills(parsed)
    return []


def _short_hash(sha256: str) -> str:
    return sha256[:8] if sha256 else "unknown"

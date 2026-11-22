"""插件目录业务编排 — PluginCatalogService（后端 TRD 阶段 2）。

依赖（决策 13，不侵入现有插件链）：
- ``PluginService.upload_pkg`` / ``install_from_local_pkg``：复用解码 + 安装。
- ``extensions.ext_storage.storage``：包体 / icon / README 字节存取。
- 本包的 extraction / domains / storage 模块。

``db`` 由 controller 注入（遵循 ``models.engine`` 注释：service 不直接 import db）。
包体大小校验在 controller 层（复用 ``PLUGIN_MAX_PACKAGE_SIZE``），service 不再重复。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from core.plugin.entities.plugin import PluginCategory, PluginInstallationSource
from core.plugin.impl.plugin import PluginInstaller
from core.plugin.plugin_service import PluginService
from libs.uuid_utils import uuidv7
from models.plugin_catalog import PluginCatalogCategory, PluginCatalogEntry, PluginCatalogStatus
from packaging.version import InvalidVersion, Version
from sqlalchemy.exc import IntegrityError

from . import domains as domain_scanner
from . import extraction
from . import storage
from .errors import (
    PluginCatalogNotFoundError,
    PluginCatalogNotListedError,
    PluginCatalogNotUnlistedError,
    PluginCatalogOrgNameConflictError,
    PluginCatalogTypeUnsupportedError,
    PluginCatalogVersionExistsError,
)

logger = logging.getLogger(__name__)


def _dump(value: Any) -> Any:
    """pydantic 模型 / 原生值 → JSON 可序列化值。"""
    if value is None:
        return None
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, (dict, list, str, int, float, bool)):
        return value
    return str(value)


def _category(manifest: Any) -> PluginCatalogCategory:
    if manifest.category == PluginCategory.Tool:
        return PluginCatalogCategory.TOOL
    if manifest.category == PluginCategory.Trigger:
        return PluginCatalogCategory.TRIGGER
    raise PluginCatalogTypeUnsupportedError()


def _map_permissions(manifest: Any) -> list[str]:
    """manifest.resource.permission → 中文文案列表（trigger 无独立权限位，固定「触发器」）。"""
    if manifest.category == PluginCategory.Trigger:
        return ["触发器"]
    perm = getattr(manifest.resource, "permission", None)
    result: list[str] = []
    tool = getattr(perm, "tool", None) if perm is not None else None
    if tool is not None and getattr(tool, "enabled", False):
        result.append("工具调用")
    model = getattr(perm, "model", None) if perm is not None else None
    if model is not None:
        for flag, label in (
            ("llm", "LLM 调用"),
            ("text_embedding", "文本向量化"),
            ("rerank", "Rerank"),
            ("tts", "TTS"),
            ("speech2text", "语音转文字"),
        ):
            if getattr(model, flag, False):
                result.append(label)
    return result


def _version_sort_key(version: str) -> tuple[int, Version]:
    try:
        return (1, Version(version))
    except InvalidVersion:
        return (0, Version("0"))


def _is_newer(candidate: PluginCatalogEntry, current: PluginCatalogEntry) -> bool:
    candidate_key = _version_sort_key(candidate.version)
    current_key = _version_sort_key(current.version)
    if candidate_key != current_key:
        return candidate_key > current_key
    return (candidate.created_at or datetime.min) > (current.created_at or datetime.min)


def _recent_time(row: PluginCatalogEntry) -> datetime:
    return getattr(row, "updated_at", None) or row.created_at or datetime.min


def _category_value(row: PluginCatalogEntry) -> str:
    category = row.category
    return category.value if isinstance(category, PluginCatalogCategory) else str(category)


def _status_value(row: PluginCatalogEntry) -> str:
    status = row.status
    return status.value if isinstance(status, PluginCatalogStatus) else str(status)


def _latest_per_plugin(rows: list[PluginCatalogEntry]) -> list[PluginCatalogEntry]:
    chosen: dict[tuple[str, str], PluginCatalogEntry] = {}
    for row in rows:
        key = (row.org, row.name)
        current = chosen.get(key)
        if current is None or _is_newer(row, current):
            chosen[key] = row
    return list(chosen.values())


class PluginCatalogService:
    def __init__(self, db: Any):
        self._db = db

    @property
    def _session(self):
        return self._db.session

    # ───────── 解码 / 上传 ─────────

    def decode(self, tenant_id: str, pkg: bytes) -> dict[str, Any]:
        """解包预览：复用 upload_pkg 解码，不落库（决策 7 全字段派生）。"""
        response = PluginService.upload_pkg(tenant_id, pkg)
        manifest = response.manifest
        return {
            "org": manifest.author,
            "name": manifest.name,
            "version": manifest.version,
            "category": manifest.category.value,
            "label": _dump(manifest.label),
            "description": _dump(manifest.description),
            "has_icon": bool(manifest.icon),
        }

    def upload(self, tenant_id: str, account_id: str, pkg: bytes) -> PluginCatalogEntry:
        """上传一个新版本。已有的 (org, name, version) 直接拒绝，不改旧行、不换包。"""
        response = PluginService.upload_pkg(tenant_id, pkg)
        manifest = response.manifest
        category = _category(manifest)  # 类型非 tool/trigger → 422

        siblings = (
            self._session.query(PluginCatalogEntry)
            .filter_by(org=manifest.author, name=manifest.name)
            .all()
        )
        if any(row.uploader_id != account_id for row in siblings):
            raise PluginCatalogOrgNameConflictError()
        if any(row.version == manifest.version for row in siblings):
            raise PluginCatalogVersionExistsError()

        readme_text = extraction.extract_readme(pkg)
        icon_bytes = extraction.extract_icon(pkg)
        capabilities = extraction.extract_capabilities(manifest, pkg)
        domains = domain_scanner.scan_domains(pkg)
        permissions = _map_permissions(manifest)
        entry_id = str(uuidv7())

        new_pkg_key = storage.save_pkg(entry_id, pkg)
        new_icon_key = storage.save_icon(entry_id, icon_bytes)
        new_readme_key = storage.save_readme(entry_id, readme_text)

        # id 在 model 上是 init=False（由 default 生成）。storage key 已按 entry_id 落盘，这里覆盖掉默认值。
        entry = PluginCatalogEntry(
            uploader_id=account_id,
            status=PluginCatalogStatus.LISTED,
            org=manifest.author,
            name=manifest.name,
            version=manifest.version,
            category=category,
            label=_dump(manifest.label) or {},
            description=_dump(manifest.description) or {},
            tags=list(manifest.tags or []),
            memory=manifest.resource.memory,
            permissions=permissions,
            domains=domains,
            manifest=manifest.model_dump(mode="json"),
            capabilities=capabilities,
            pkg_key=new_pkg_key,
            icon_key=new_icon_key,
            readme_key=new_readme_key,
        )
        entry.id = entry_id
        self._session.add(entry)

        try:
            self._session.commit()
        except IntegrityError:
            self._session.rollback()
            # 并发撞 (org, name, version) 唯一索引 → 清掉刚写入的孤儿 storage 字节
            storage.delete_keys(new_pkg_key, new_icon_key, new_readme_key)
            raise PluginCatalogVersionExistsError()
        return entry

    # ───────── 状态操作 ─────────

    def unlist(self, account_id: str, entry_id: str) -> PluginCatalogEntry:
        entry = self._get_owned(account_id, entry_id)
        if entry.status != PluginCatalogStatus.UNLISTED:
            entry.status = PluginCatalogStatus.UNLISTED
            self._session.commit()
        return entry

    def relist(self, account_id: str, entry_id: str) -> PluginCatalogEntry:
        entry = self._get_owned(account_id, entry_id)
        if entry.status != PluginCatalogStatus.LISTED:
            entry.status = PluginCatalogStatus.LISTED
            self._session.commit()
        return entry

    def delete(self, account_id: str, entry_id: str) -> None:
        """已上架版本不能删。已下架且属于本人的版本删行，并清掉包体 / icon / README。

        工作空间里已经装上的插件由 plugin_daemon 自己管，删目录行不会卸载它们。
        """
        entry = self._get_owned(account_id, entry_id)
        if _status_value(entry) != PluginCatalogStatus.UNLISTED:
            raise PluginCatalogNotUnlistedError()
        pkg_key, icon_key, readme_key = entry.pkg_key, entry.icon_key, entry.readme_key
        self._session.delete(entry)
        self._session.commit()
        try:
            storage.delete_keys(pkg_key, icon_key, readme_key)
        except Exception:
            logger.warning("catalog delete: storage cleanup failed for %s", entry_id, exc_info=True)

    # ───────── 安装 / 查询 ─────────

    def install_from_catalog(self, tenant_id: str, entry_id: str):
        entry = self._session.get(PluginCatalogEntry, entry_id)
        if entry is None:
            raise PluginCatalogNotFoundError()
        if entry.status != PluginCatalogStatus.LISTED:
            raise PluginCatalogNotListedError()
        pkg = storage.load_pkg(entry.pkg_key)
        # 三段式：取包 → upload_pkg → install_from_local_pkg（与本地包安装共享策略，不绕过）
        response = PluginService.upload_pkg(tenant_id, pkg)
        return PluginService.install_from_local_pkg(tenant_id, [response.unique_identifier])

    def switch_installed_version(
        self, tenant_id: str, entry_id: str, original_plugin_unique_identifier: str
    ):
        """把工作空间里已安装的目录插件换成另一个已上架版本。包内容不改，只换安装目标。"""
        entry = self.get_entry(entry_id)
        if entry.status != PluginCatalogStatus.LISTED:
            raise PluginCatalogNotListedError()
        response = PluginService.upload_pkg(tenant_id, storage.load_pkg(entry.pkg_key))
        if response.unique_identifier == original_plugin_unique_identifier:
            return {"all_installed": True, "task_id": ""}
        result = PluginInstaller().upgrade_plugin(
            tenant_id,
            original_plugin_unique_identifier,
            response.unique_identifier,
            PluginInstallationSource.Package,
            {"plugin_unique_identifier": response.unique_identifier},
        )
        PluginService.invalidate_plugin_model_providers_cache(tenant_id)
        return result

    def get_entry(self, entry_id: str) -> PluginCatalogEntry:
        entry = self._session.get(PluginCatalogEntry, entry_id)
        if entry is None:
            raise PluginCatalogNotFoundError()
        return entry

    def get_visible_entry(self, entry_id: str, account_id: str) -> PluginCatalogEntry:
        """已上架版本对登录用户可见。已下架版本只对上传者可见。"""
        entry = self.get_entry(entry_id)
        if _status_value(entry) != PluginCatalogStatus.LISTED and entry.uploader_id != account_id:
            raise PluginCatalogNotFoundError()
        return entry

    def get_icon_bytes(self, entry_id: str) -> bytes | None:
        entry = self.get_entry(entry_id)
        if entry.icon_key:
            return storage.load_icon(entry.icon_key)
        # 早期上传用了 daemon 改写后的 icon 文件名，zip 里对不上，icon_key 是空的。这里从包里补一次。
        icon_bytes = extraction.extract_icon(storage.load_pkg(entry.pkg_key))
        if not icon_bytes:
            return None
        entry.icon_key = storage.save_icon(entry.id, icon_bytes)
        self._session.commit()
        return icon_bytes

    def get_readme_text(self, entry_id: str) -> str | None:
        entry = self.get_entry(entry_id)
        return storage.load_readme(entry.readme_key) if entry.readme_key else None

    def list_entries(
        self, category: PluginCatalogCategory, page: int, limit: int
    ) -> tuple[list[PluginCatalogEntry], int]:
        """内部市场每个 org/name 只露出已上架版本里最新的一个。"""
        rows = (
            self._session.query(PluginCatalogEntry)
            .filter_by(status=PluginCatalogStatus.LISTED, category=category)
            .all()
        )
        latest = _latest_per_plugin(rows)
        latest.sort(key=lambda row: row.created_at or datetime.min, reverse=True)
        total = len(latest)
        start = (page - 1) * limit
        return latest[start : start + limit], total

    def list_versions(self, org: str, name: str, *, viewer_id: str | None = None) -> list[PluginCatalogEntry]:
        """已上架版本对所有人可见。已下架版本只返回给它的上传者。"""
        rows = self._session.query(PluginCatalogEntry).filter_by(org=org, name=name).all()
        visible = [
            row
            for row in rows
            if _status_value(row) == PluginCatalogStatus.LISTED
            or (viewer_id is not None and row.uploader_id == viewer_id)
        ]
        return sorted(
            visible,
            key=lambda row: (_version_sort_key(row.version), row.created_at or datetime.min),
            reverse=True,
        )

    def my_entries(
        self, account_id: str, category: PluginCatalogCategory | None, page: int, limit: int
    ) -> tuple[list[PluginCatalogEntry], int]:
        """我的插件每个 org/name 只显示最新版本。历史版本留在详情里切换。"""
        latest = _latest_per_plugin(self._owned_rows(account_id, category))
        latest.sort(key=_recent_time, reverse=True)
        total = len(latest)
        start = (page - 1) * limit
        return latest[start : start + limit], total

    def my_summary(self, account_id: str) -> dict[str, int]:
        """按插件计数，不按版本行计数。已下架只统计最新版本处于下架的插件。"""
        latest = _latest_per_plugin(self._owned_rows(account_id, None))
        return {
            "total": len(latest),
            "tool": sum(1 for row in latest if _category_value(row) == PluginCatalogCategory.TOOL),
            "trigger": sum(1 for row in latest if _category_value(row) == PluginCatalogCategory.TRIGGER),
            "unlisted": sum(1 for row in latest if _status_value(row) == PluginCatalogStatus.UNLISTED),
        }

    def _owned_rows(
        self, account_id: str, category: PluginCatalogCategory | None
    ) -> list[PluginCatalogEntry]:
        filters: dict[str, Any] = {"uploader_id": account_id}
        if category is not None:
            filters["category"] = category
        return self._session.query(PluginCatalogEntry).filter_by(**filters).all()

    def _get_owned(self, account_id: str, entry_id: str) -> PluginCatalogEntry:
        entry = self._session.get(PluginCatalogEntry, entry_id)
        if entry is None or entry.uploader_id != account_id:
            # 非本人条目一律 404，避免暴露目录内他人条目存在性
            raise PluginCatalogNotFoundError()
        return entry

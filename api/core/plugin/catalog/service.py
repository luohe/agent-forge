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
from typing import Any

from core.plugin.entities.plugin import PluginCategory
from core.plugin.plugin_service import PluginService
from libs.uuid_utils import uuidv7
from models.plugin_catalog import PluginCatalogCategory, PluginCatalogEntry, PluginCatalogStatus
from sqlalchemy.exc import IntegrityError

from . import domains as domain_scanner
from . import extraction
from . import storage
from .errors import (
    PluginCatalogNotListedError,
    PluginCatalogNotFoundError,
    PluginCatalogNotUnlistedError,
    PluginCatalogOrgNameConflictError,
    PluginCatalogTypeUnsupportedError,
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
        """上传 / 覆盖（决策 3 / 4 / 7）。"""
        response = PluginService.upload_pkg(tenant_id, pkg)
        manifest = response.manifest
        category = _category(manifest)  # 类型非 tool/trigger → 422

        readme_text = extraction.extract_readme(pkg)
        icon_bytes = extraction.extract_icon(pkg)
        capabilities = extraction.extract_capabilities(manifest, pkg)
        domains = domain_scanner.scan_domains(pkg)
        permissions = _map_permissions(manifest)

        existing = (
            self._session.query(PluginCatalogEntry)
            .filter_by(org=manifest.author, name=manifest.name)
            .first()
        )
        if existing is not None and existing.uploader_id != account_id:
            raise PluginCatalogOrgNameConflictError()

        entry_id = existing.id if existing is not None else str(uuidv7())

        # 先写 storage（key 按 entry_id 稳定，覆盖即原地替换字节）
        new_pkg_key = storage.save_pkg(entry_id, pkg)
        new_icon_key = storage.save_icon(entry_id, icon_bytes)
        new_readme_key = storage.save_readme(entry_id, readme_text)

        values = dict(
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

        if existing is None:
            # id 在 model 上是 init=False（由 default 生成）。storage key 已按 entry_id 落盘，这里覆盖掉默认值。
            entry = PluginCatalogEntry(
                uploader_id=account_id,
                status=PluginCatalogStatus.LISTED,
                **values,
            )
            entry.id = entry_id
            self._session.add(entry)
        else:
            old_icon_key = existing.icon_key
            old_readme_key = existing.readme_key
            for key, value in values.items():
                setattr(existing, key, value)
            entry = existing
            # 覆盖已下架保持已下架（决策 4）：status 不动。
            # 覆盖后 icon / README 变没了的旧字节清理。
            if old_icon_key and old_icon_key != new_icon_key:
                storage.delete_keys(old_icon_key)
            if old_readme_key and old_readme_key != new_readme_key:
                storage.delete_keys(old_readme_key)

        try:
            self._session.commit()
        except IntegrityError:
            self._session.rollback()
            # 并发撞 (org, name) 唯一索引 → 清掉刚写入的孤儿 storage 字节，转 409
            if existing is None:
                storage.delete_keys(new_pkg_key, new_icon_key, new_readme_key)
            raise PluginCatalogOrgNameConflictError()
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
        entry = self._get_owned(account_id, entry_id)
        if entry.status != PluginCatalogStatus.UNLISTED:
            raise PluginCatalogNotUnlistedError()
        keys = (entry.pkg_key, entry.icon_key, entry.readme_key)
        self._session.delete(entry)
        self._session.commit()
        storage.delete_keys(*keys)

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

    def get_entry(self, entry_id: str) -> PluginCatalogEntry:
        entry = self._session.get(PluginCatalogEntry, entry_id)
        if entry is None:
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
        base = self._session.query(PluginCatalogEntry).filter_by(
            status=PluginCatalogStatus.LISTED, category=category
        )
        total = base.count()
        items = (
            base.order_by(PluginCatalogEntry.updated_at.desc())
            .offset((page - 1) * limit)
            .limit(limit)
            .all()
        )
        return items, total

    def my_entries(
        self, account_id: str, category: PluginCatalogCategory | None, page: int, limit: int
    ) -> tuple[list[PluginCatalogEntry], int]:
        base = self._session.query(PluginCatalogEntry).filter_by(uploader_id=account_id)
        if category is not None:
            base = base.filter_by(category=category)
        total = base.count()
        items = (
            base.order_by(PluginCatalogEntry.updated_at.desc())
            .offset((page - 1) * limit)
            .limit(limit)
            .all()
        )
        return items, total

    def my_summary(self, account_id: str) -> dict[str, int]:
        """我的插件汇总（总数 / 工具 / 触发器 / 已下架），供页头统计。"""
        base = self._session.query(PluginCatalogEntry).filter_by(uploader_id=account_id)
        return {
            "total": base.count(),
            "tool": base.filter_by(category=PluginCatalogCategory.TOOL).count(),
            "trigger": base.filter_by(category=PluginCatalogCategory.TRIGGER).count(),
            "unlisted": base.filter_by(status=PluginCatalogStatus.UNLISTED).count(),
        }

    # ───────── helpers ─────────

    def _get_owned(self, account_id: str, entry_id: str) -> PluginCatalogEntry:
        entry = self._session.get(PluginCatalogEntry, entry_id)
        if entry is None or entry.uploader_id != account_id:
            # 非本人条目一律 404，避免暴露目录内他人条目存在性
            raise PluginCatalogNotFoundError()
        return entry

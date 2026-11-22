"""插件目录 — 全站一份的插件资产表（只收 tool / trigger）。

目录只管「我的插件」资产面（上传 / 覆盖 / 下架 / 重新上架 / 删除）与内部目录 Tab 列表；
安装结果按工作空间由 plugin_daemon 自管，与本表无强关联。

存储边界（对齐 plugin-catalog-mvp 决策 9 / 12 / 13）：
- 目录全站一份，无 tenant / workspace 维度；上传者用 ``uploader_id``（账号）记录。
- 包体 / icon / README 的字节不落 DB，只落 ``api/extensions/storage``，DB 存 key。
- ``(org, name, version)`` 全局唯一。同一插件可以有多个版本，已有版本不能覆盖、不能删除。
- 状态机：``listed -> unlisted``（可逆，重新上架）；硬删除仅允许 unlisted。
- ``manifest`` 存 PluginDeclaration 全量；``capabilities`` 存工具/事件明细；
  ``label``/``description`` 存 i18n 对象；``permissions`` 存权限位映射后的中文文案；
  ``domains`` 存存包时扫描出的出网主机（空数组 = 无出网）。
"""

import sqlalchemy as sa
from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import BigInteger, DateTime, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import TypeBase
from .types import EnumText, StringUUID


class PluginCatalogCategory(StrEnum):
    """目录只收这两类插件"""

    TOOL = "tool"
    TRIGGER = "trigger"


class PluginCatalogStatus(StrEnum):
    """上架状态：listed -> unlisted 可逆（重新上架）；硬删除仅允许 unlisted"""

    LISTED = "listed"
    UNLISTED = "unlisted"


class PluginCatalogEntry(TypeBase):
    """插件目录条目"""

    __tablename__ = "plugin_catalog_entries"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="plugin_catalog_entries_pkey"),
        sa.UniqueConstraint("org", "name", "version", name="uq_plugin_catalog_org_name_version"),
        Index("idx_plugin_catalog_category_status", "category", "status"),
        Index("idx_plugin_catalog_uploader", "uploader_id"),
    )

    id: Mapped[str] = mapped_column(
        StringUUID, insert_default=lambda: str(uuid4()), default_factory=lambda: str(uuid4()), init=False
    )

    # ─────── 身份（来自 manifest）───────
    org: Mapped[str] = mapped_column(String(64), nullable=False, comment="manifest author")
    name: Mapped[str] = mapped_column(String(128), nullable=False, comment="manifest name")
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[PluginCatalogCategory] = mapped_column(
        EnumText(PluginCatalogCategory, length=16), nullable=False, comment="tool | trigger"
    )

    # ─────── manifest 派生字段（无默认值，service 必填）───────
    label: Mapped[dict] = mapped_column(sa.JSON, nullable=False, comment="i18n 对象")
    description: Mapped[dict] = mapped_column(sa.JSON, nullable=False, comment="i18n 对象")
    tags: Mapped[list] = mapped_column(sa.JSON, nullable=False)
    memory: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="resource.memory 字节")
    permissions: Mapped[list] = mapped_column(sa.JSON, nullable=False, comment="权限位映射后的中文文案")
    domains: Mapped[list] = mapped_column(sa.JSON, nullable=False, comment="出网域名扫描结果")

    # ─────── 渲染 / 安装数据 ───────
    manifest: Mapped[dict] = mapped_column(sa.JSON, nullable=False, comment="PluginDeclaration 全量")
    capabilities: Mapped[dict] = mapped_column(sa.JSON, nullable=False, comment="工具/事件明细")

    # ─────── storage key（字节在 extensions/storage，DB 只存 key）───────
    pkg_key: Mapped[str] = mapped_column(String(255), nullable=False)

    # ─────── 归属与状态 ───────
    uploader_id: Mapped[str] = mapped_column(StringUUID, nullable=False, comment="上传者账号")
    status: Mapped[PluginCatalogStatus] = mapped_column(
        EnumText(PluginCatalogStatus, length=16),
        nullable=False,
        default=PluginCatalogStatus.LISTED,
        server_default=sa.text("'listed'"),
    )

    # ─────── 可空 storage key（带默认值，排在无默认值字段之后）───────
    icon_key: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)
    readme_key: Mapped[str | None] = mapped_column(String(255), nullable=True, default=None)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp(), init=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
        init=False,
    )

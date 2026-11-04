"""App 级一键登录态授权配置(app-bulk-login-binding, ADR 决策 6)。

领域定位:
- 与 ``OfflineLoginBinding`` 同级的兄弟领域对象,表达「该 App 的批量授权策略」,
  不是 App 本体属性;独立 ``updated_by / updated_at`` 审计,不污染 ``App.updated_*``。
- 未来远程调用扩展(``allowed_remote_callers`` 等)的预期存储点;``enabled_remote``
  一期仅 schema 预留(默认 False),无 UI/写路径(ADR 决策 7)。

风格约定(与 ``offline_login_bindings`` 一致):
- 无 ForeignKey;``tenant_id / app_id / updated_by`` 为纯 StringUUID 列,
  边界由应用层维护。
- 唯一约束 ``UNIQUE(tenant_id, app_id)``:一个 App 至多一份 bulk 配置。
- ``policy × custom_days`` 一致性校验在应用层(Pydantic + service 防御),
  不下推 DB CHECK。
"""

from datetime import datetime
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import Boolean, DateTime, Index, Integer, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import TypeBase
from .offline_login_binding import UserExpiresPolicy
from .types import EnumText, StringUUID


class AppLoginBindingBulkConfig(TypeBase):
    """App 的批量授权配置源(单表单实例)"""

    __tablename__ = "app_login_binding_bulk_config"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="app_login_binding_bulk_config_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", name="uq_app_login_binding_bulk_config"),
        Index("idx_app_login_binding_bulk_config_app", "tenant_id", "app_id"),
    )

    id: Mapped[str] = mapped_column(
        StringUUID, insert_default=lambda: str(uuid4()), default_factory=lambda: str(uuid4()), init=False
    )

    # ─────── 归属(纯 StringUUID,应用层维护边界)───────
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)

    # ─────── 授权策略(复用 UserExpiresPolicy,不新枚举)───────
    default_expires_policy: Mapped[UserExpiresPolicy] = mapped_column(
        EnumText(UserExpiresPolicy, length=16), nullable=False
    )
    custom_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None, comment="仅 policy=custom_days 时有值(1..90);否则必须为 NULL"
    )

    # ─────── 开关(schema 默认值承担;一期无 UI 写入口)───────
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa.true(), comment="console 一键触发总闸"
    )
    # v3 起字段冻结(v3 决策 5):密钥的存在=开通,删完所有 olb- key=关闭;代码不再读/写此列。
    enabled_remote: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sa.false(), comment="远程调用预留(ADR 决策 7)"
    )

    # ─────── v3 行级选择 blob(决策 7)───────
    # 形状:{"version": 1, "items": [{scope_type, scope_id, tool_id, registered_domain,
    #        declaration_type, selected, user_expires_policy|None, custom_days|None}, ...]}
    # NULL 表示「从未保存过」 — Service API 远程端点对此返回 404 bulk_selection_not_found(决策 9)。
    selections: Mapped[dict | None] = mapped_column(
        sa.JSON, nullable=True, default=None, comment="⚙ 设置弹窗持久化的行级选择 blob"
    )

    # ─────── 审计 ───────
    updated_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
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

"""脱机登录态绑定 — PG 长期表 Source of Truth。

由 ``trigger_login_bindings`` 统一泛化而来(service-api-login-binding, ADR 决策 2):
绑定回答的问题是"该脱机入口(trigger 或 Service API)能否持有某域登录态",
与入口种类无关;入口维度用 ``scope_type + scope_id`` 显式判别。

存储边界(沿用 trigger-login-binding 决策 8):
- 唯一敏感列是 ``wrapped_capture``(AES-256-GCM base64,KEK 由离线域 KEK 派生);
  其他列均为业务必须明文(查询/索引/审计需要)。
- 状态机单向 ``active → revoked / expired``,不允许复活;重新捕获必须新 INSERT。
- 第一期**不**新增 ``notified_offsets`` 列。

表级不变量:
- ``UNIQUE(tenant_id, scope_type, scope_id, registered_domain)``:
  同一 (scope, domain) 一条 binding;``app_id`` 仅是冗余便于 JOIN,不入唯一约束。
- ``scope_type='trigger'`` 行: ``scope_id`` = trigger_id;
  ``scope_type='service_api'`` 行: ``scope_id`` = app_id(应用层不变式 ``app_id == scope_id``)。
- ``effective_expires_at`` 冗余持久化,只在创建/重捕获/PATCH 三个时刻重算。
"""

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy import BigInteger, DateTime, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from .base import TypeBase
from .types import EnumText, LongText, StringUUID


class CaptureSource(StrEnum):
    """明文来源路径"""

    FORWARD = "forward"  # 浏览器 console 请求 Cookie 头直接拷贝,不调目标站
    EXCHANGE = "exchange"  # 复用 perform_login_exchange 调目标站


class OfflineLoginBindingScope(StrEnum):
    """绑定归属的脱机入口(scope 判别)。

    取值即 ``scope_type`` 列的合法值;运行时按入口构造查询谓词,
    不存在跨 scope 的 union(本期无 app 共享级, ADR 决策 1)。
    """

    TRIGGER = "trigger"  # scope_id = trigger_id
    SERVICE_API = "service_api"  # scope_id = app_id


class OfflineLoginBindingStatus(StrEnum):
    """状态机单向:active → revoked / expired"""

    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"


class UserExpiresPolicy(StrEnum):
    """用户配置的过期策略(三层 min 之一)。

    取值只剩 ``follow_cookie`` / ``custom_days``;P5 起 ``max_cap`` 已下线
    (数学上与 ``follow_cookie`` 等价 — 三层 min 里 ``user_computed = now + TTL_CAP``
    与 ``cap_floor = now + TTL_CAP`` 相同,min 后无差别)。
    """

    FOLLOW_COOKIE = "follow_cookie"  # effective = item_expires_at(可能再被 TTL_CAP 削顶)
    CUSTOM_DAYS = "custom_days"  # effective = now + custom_days * 86400


class RevokedReason(StrEnum):
    """撤销/过期原因(仅 status != active 时有值)"""

    MANUAL = "manual"  # 用户在控制台点撤销
    LOGOUT = "logout"  # AccountService.logout 触发的级联
    ACCOUNT_INACTIVE = "account_inactive"  # 账号被停用 / 租户转移
    POLICY_SHRINK = "policy_shrink"  # PATCH user_expires_policy 时缩小到 <= now
    CAP_FLOOR = "cap_floor"  # 创建/重捕获时按 TTL_CAP 削顶后立即过期


class OfflineLoginBinding(TypeBase):
    """脱机登录态绑定。

    一期不支持复活;重新捕获走 INSERT 新行(由 service 决定先 revoke 旧行或直接 unique 冲突拒绝)。
    """

    __tablename__ = "offline_login_bindings"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="offline_login_bindings_pkey"),
        sa.UniqueConstraint(
            "tenant_id", "scope_type", "scope_id", "registered_domain", name="unique_offline_login_binding"
        ),
        Index("idx_offline_login_binding_tenant_scope", "tenant_id", "scope_type", "scope_id"),
        Index("idx_offline_login_binding_account", "account_id"),
        Index("idx_offline_login_binding_status_expires", "status", "effective_expires_at"),
        Index("idx_offline_login_binding_registered_domain", "registered_domain"),
    )

    id: Mapped[str] = mapped_column(
        StringUUID, insert_default=lambda: str(uuid4()), default_factory=lambda: str(uuid4()), init=False
    )

    # ─────── 归属(owner chain,全部必需)───────
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    scope_type: Mapped[OfflineLoginBindingScope] = mapped_column(
        EnumText(OfflineLoginBindingScope, length=16),
        nullable=False,
        comment="脱机入口判别: trigger | service_api",
    )
    scope_id: Mapped[str] = mapped_column(
        StringUUID,
        nullable=False,
        comment="scope 实体 id: trigger 行为 trigger_id;service_api 行为 app_id(== app_id)",
    )
    account_id: Mapped[str] = mapped_column(StringUUID, nullable=False)

    # ─────── 绑定对象 ───────
    registered_domain: Mapped[str] = mapped_column(String(255), nullable=False)

    # ─────── 捕获来源与密文 ───────
    capture_source: Mapped[CaptureSource] = mapped_column(
        EnumText(CaptureSource, length=20), nullable=False, comment="forward | exchange"
    )
    wrapped_capture: Mapped[str] = mapped_column(
        LongText, nullable=False, comment="AES-256-GCM base64(nonce+ct+tag);KEK 由 derive_kek 派生"
    )

    # ─────── TTL 三要素(全部必需)───────
    item_expires_at: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="捕获项自然寿命 epoch 秒;创建时 fixed,重捕获时刷新"
    )
    effective_expires_at: Mapped[int] = mapped_column(
        BigInteger, nullable=False, comment="min(item, user_computed, now+TTL_CAP);冗余持久化"
    )

    # ─────── 默认值字段(必须放必需字段之后,dataclass 排序约束)───────
    tenant_capture_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1", comment="KEK 版本;密钥轮换时 +1"
    )
    user_expires_policy: Mapped[UserExpiresPolicy] = mapped_column(
        EnumText(UserExpiresPolicy, length=20),
        nullable=False,
        default=UserExpiresPolicy.FOLLOW_COOKIE,
        server_default="follow_cookie",
    )
    custom_days: Mapped[int | None] = mapped_column(
        Integer, nullable=True, default=None, comment="仅 CUSTOM_DAYS 模式有值;其他策略必须为 NULL"
    )

    # ─────── 状态机 ───────
    status: Mapped[OfflineLoginBindingStatus] = mapped_column(
        EnumText(OfflineLoginBindingStatus, length=20),
        nullable=False,
        default=OfflineLoginBindingStatus.ACTIVE,
        server_default="active",
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, default=None)
    revoked_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True, default=None)
    revoked_reason: Mapped[RevokedReason | None] = mapped_column(
        EnumText(RevokedReason, length=32), nullable=True, default=None
    )

    # ─────── 审计 ───────
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, default=None, comment="最后一次 prepare_for_run 取用处"
    )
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

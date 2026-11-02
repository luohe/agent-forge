"""App 级一键授权配置服务 (TRD §3.2 / ADR 决策 6)。

职责:
- ``get_by_app`` / ``require``: 按 ``(tenant_id, app_id)`` 读取单一份 bulk 配置;
  未配置时 ``require`` 抛 ``BulkConfigMissingError``(controller 按端点语义翻
  404 ``bulk_config_not_found`` / ``bulk_config_missing``)。
- ``upsert``: 存在 UPDATE、不存在 INSERT;并发首配置由唯一约束
  ``uq_app_login_binding_bulk_config`` 兜底,catch ``IntegrityError`` 后经
  SAVEPOINT 回退重读已有行走 UPDATE 路径,两个并发 PUT 都收敛为成功。
- 服务层防御校验 ``policy × custom_days`` 一致性(防 controller 绕过 Pydantic),
  不一致抛 ``BulkConfigInvalidPolicyError``(controller 翻 400 ``invalid_policy``)。

事务约定(与 ``OfflineLoginBindingService`` 一致):
- 全部静态方法只 flush,不 commit;Session 由 controller 持有并提交。
- 内部仅使用 ``begin_nested()`` SAVEPOINT 做冲突回退,不触碰外层事务。
- RBAC 与 tenant 推导已在 controller 完成,service 只按显式参数执行。

本模块不含任何敏感明文,日志仅可记录 tenant_id / app_id / config_id 等结构化
metadata。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from models.app_login_binding_bulk_config import AppLoginBindingBulkConfig
from models.offline_login_binding import UserExpiresPolicy
from services.offline_login_binding.service import OfflineLoginBindingError

logger = logging.getLogger(__name__)

# 与契约 §4.2 ``Field(ge=1, le=90)`` 一致的 custom_days 取值域。
_MAX_CUSTOM_DAYS = 90


class BulkConfigError(OfflineLoginBindingError):
    """bulk 配置错误基类。"""


class BulkConfigMissingError(BulkConfigError):
    """未配置 — controller 翻 404 bulk_config_missing / bulk_config_not_found。"""


class BulkConfigInvalidPolicyError(BulkConfigError):
    """策略与 custom_days 不配套 — controller 翻 400 invalid_policy。"""


class BulkDisabledError(BulkConfigError):
    """config.enabled=False — controller 翻 400 bulk_disabled。"""


class AppLoginBindingBulkConfigService:
    """App 级一键授权配置单表单实例的读写服务。"""

    @staticmethod
    def get_by_app(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig | None:
        return session.execute(
            select(AppLoginBindingBulkConfig).where(
                AppLoginBindingBulkConfig.tenant_id == tenant_id,
                AppLoginBindingBulkConfig.app_id == app_id,
            )
        ).scalar_one_or_none()

    @staticmethod
    def require(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig:
        """未配置 → 抛 ``BulkConfigMissingError``。被 bulk_authorize 使用。"""
        config = AppLoginBindingBulkConfigService.get_by_app(tenant_id=tenant_id, app_id=app_id, session=session)
        if config is None:
            raise BulkConfigMissingError(f"bulk config not found for app {app_id}")
        return config

    @staticmethod
    def upsert(
        *,
        tenant_id: str,
        app_id: str,
        default_expires_policy: UserExpiresPolicy,
        custom_days: int | None,
        updated_by: str,
        session: Session,
    ) -> AppLoginBindingBulkConfig:
        """存在 UPDATE、不存在 INSERT;并发首配置经唯一约束 + SAVEPOINT 收敛为重读更新。"""
        _validate_policy_consistency(default_expires_policy=default_expires_policy, custom_days=custom_days)

        config = _select_for_update(tenant_id=tenant_id, app_id=app_id, session=session)
        if config is None:
            config = AppLoginBindingBulkConfig(
                tenant_id=tenant_id,
                app_id=app_id,
                default_expires_policy=default_expires_policy,
                custom_days=custom_days,
                updated_by=updated_by,
            )
            try:
                with session.begin_nested():
                    session.add(config)
                    session.flush()
            except IntegrityError:
                # 并发首配置:唯一约束兜底 — SAVEPOINT 内的工作已回退,
                # 重读对手写入的行(此刻应已可见),改走 UPDATE 路径。
                config = _select_for_update(tenant_id=tenant_id, app_id=app_id, session=session)
                if config is None:  # 理论不可达;防御对手恰好回滚
                    raise BulkConfigError("concurrent bulk config insert rolled back")
                _apply_policy(
                    config,
                    default_expires_policy=default_expires_policy,
                    custom_days=custom_days,
                    updated_by=updated_by,
                )
                session.flush()
        else:
            _apply_policy(
                config,
                default_expires_policy=default_expires_policy,
                custom_days=custom_days,
                updated_by=updated_by,
            )
            session.flush()

        logger.info("bulk config upserted: tenant_id=%s app_id=%s config_id=%s", tenant_id, app_id, config.id)
        return config


def _select_for_update(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig | None:
    # SQLite 方言静默忽略 FOR UPDATE(Postgres 生效);单测与生产共用同一条路径。
    return session.execute(
        select(AppLoginBindingBulkConfig)
        .where(
            AppLoginBindingBulkConfig.tenant_id == tenant_id,
            AppLoginBindingBulkConfig.app_id == app_id,
        )
        .with_for_update()
    ).scalar_one_or_none()


def _apply_policy(
    config: AppLoginBindingBulkConfig,
    *,
    default_expires_policy: UserExpiresPolicy,
    custom_days: int | None,
    updated_by: str,
) -> None:
    config.default_expires_policy = default_expires_policy
    config.custom_days = custom_days
    config.updated_by = updated_by


def _validate_policy_consistency(*, default_expires_policy: UserExpiresPolicy, custom_days: int | None) -> None:
    if default_expires_policy == UserExpiresPolicy.CUSTOM_DAYS:
        if custom_days is None or not (1 <= custom_days <= _MAX_CUSTOM_DAYS):
            raise BulkConfigInvalidPolicyError(
                f"custom_days must be in [1, {_MAX_CUSTOM_DAYS}] when policy=custom_days"
            )
    elif custom_days is not None:
        raise BulkConfigInvalidPolicyError("custom_days must be None unless policy=custom_days")

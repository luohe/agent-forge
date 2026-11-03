"""App 级一键授权配置服务 (v2 缩容, 契约 §12.1 / TRD §9)。

v2 修订 (2026-11-03, ADR 决策 8/9):

- **活字段仅 ``enabled_remote``**:`get_by_app` / ``upsert`` 只读写该列 +
  ``updated_by`` 审计。``require`` 与 ``BulkConfigMissingError`` /
  ``BulkDisabledError`` 随 ``bulk_config_missing`` / ``bulk_disabled``
  wire code 一并下线 —— bulk_authorize 改 items 驱动后不再读 app 级配置。
- **冻结列** (契约 §12.3):``default_expires_policy / custom_days / enabled``
  应用层不再读写, DDL 不动、存量保留。仅 INSERT 新行时为 NOT NULL 的
  ``default_expires_policy`` 填 ``FOLLOW_COOKIE`` 占位值 —— 与 ``custom_days
  默认 NULL`` 自洽, 仅供 GET 响应形状与存量 reader 向后兼容。
- **保留** ``validate_policy_consistency`` + ``BulkConfigInvalidPolicyError``
  公用件:bulk_authorize 的 items 行级联合校验 (TRD §9.1) 复用同一规则与错误。

并发 (不变): ``upsert`` 存在 UPDATE、不存在 INSERT;并发首配置由唯一约束
``uq_app_login_binding_bulk_config`` 兜底,撞 ``IntegrityError`` 后经 SAVEPOINT
回退重读已有行走 UPDATE 路径,两个并发 PUT 都收敛为成功。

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

# policy × custom_days 联合校验的取值域 (与单行 confirm 同规则)。
_MAX_CUSTOM_DAYS = 90


class BulkConfigError(OfflineLoginBindingError):
    """bulk 配置错误基类。"""


class BulkConfigInvalidPolicyError(BulkConfigError):
    """策略与 custom_days 不配套 — controller 翻 400 invalid_policy。"""


def validate_policy_consistency(*, user_expires_policy: UserExpiresPolicy, custom_days: int | None) -> None:
    """``policy × custom_days`` 联合校验 (与单行 confirm 同规则)。

    被 ``OfflineLoginBindingService.bulk_authorize`` 的 items 前置校验复用;
    不配套抛 ``BulkConfigInvalidPolicyError`` (controller 翻 400 ``invalid_policy``)。
    """
    if user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS:
        if custom_days is None or not (1 <= custom_days <= _MAX_CUSTOM_DAYS):
            raise BulkConfigInvalidPolicyError(
                f"custom_days must be in [1, {_MAX_CUSTOM_DAYS}] when policy=custom_days"
            )
    elif custom_days is not None:
        raise BulkConfigInvalidPolicyError("custom_days must be None unless policy=custom_days")


class AppLoginBindingBulkConfigService:
    """App 级一键授权配置单表单实例的读写服务 (v2: 仅 ``enabled_remote``)。"""

    @staticmethod
    def get_by_app(*, tenant_id: str, app_id: str, session: Session) -> AppLoginBindingBulkConfig | None:
        return session.execute(
            select(AppLoginBindingBulkConfig).where(
                AppLoginBindingBulkConfig.tenant_id == tenant_id,
                AppLoginBindingBulkConfig.app_id == app_id,
            )
        ).scalar_one_or_none()

    @staticmethod
    def upsert(
        *,
        tenant_id: str,
        app_id: str,
        enabled_remote: bool,
        updated_by: str,
        session: Session,
    ) -> AppLoginBindingBulkConfig:
        """存在 UPDATE、不存在 INSERT;并发首配置经唯一约束 + SAVEPOINT 收敛为重读更新。

        冻结列 (``default_expires_policy / custom_days / enabled``) 只在新行
        INSERT 时由占位值/ schema 默认落地, UPDATE 路径不触碰 (契约 §12.3)。
        """
        config = _select_for_update(tenant_id=tenant_id, app_id=app_id, session=session)
        if config is None:
            config = AppLoginBindingBulkConfig(
                tenant_id=tenant_id,
                app_id=app_id,
                # 冻结列占位:NOT NULL 且 schema 无 server_default,必须落值;
                # FOLLOW_COOKIE × custom_days=NULL 保持冻结初衷的自洽形态。
                default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                enabled_remote=enabled_remote,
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
                _apply_switches(config, enabled_remote=enabled_remote, updated_by=updated_by)
                session.flush()
        else:
            _apply_switches(config, enabled_remote=enabled_remote, updated_by=updated_by)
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


def _apply_switches(config: AppLoginBindingBulkConfig, *, enabled_remote: bool, updated_by: str) -> None:
    config.enabled_remote = enabled_remote
    config.updated_by = updated_by

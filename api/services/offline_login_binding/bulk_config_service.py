"""App 级一键授权配置读写服务 (v3, app-remote-login-binding ADR 决策 5/6/7)。

v3 修订 (2026-11-04):

- **活字段切换** ``enabled_remote`` → ``selections`` : ``upsert`` 不再接 ``enabled_remote``,
  改接 ``selections``(决策 7);``enabled_remote`` 字段保留 DDL 但任何代码路径不再
  读/写(决策 5:密钥的存在=开通, 删完所有 olb- key=关闭)。
- **行级校验** ``validate_row_selections`` 新函数:对 ``selected=true`` 且
  ``user_expires_policy`` 非 NULL 的行执行 policy × custom_days 联合校验 (沿用
  v2 ``validate_policy_consistency``;``policy=NULL`` 接受,决策 6 运行时 fallback
  到 binding);``selected=false`` 行不校验。
- **冻结列**(契约 §12.3 不变): ``default_expires_policy / custom_days / enabled``
  应用层不再读写,DDL 不动、存量保留;仅 INSERT 新行时如果 schema 要求 NOT NULL 落
  ``FOLLOW_COOKIE`` 占位。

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
from typing import Any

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


def validate_row_selections(items: list[dict[str, Any]]) -> None:
    """对 selections blob 中的每行做策略一致性校验 (v3 决策 7)。

    规则:

    - ``selected=false`` 的行不校验(留作未来重启用);
    - ``selected=true`` 且 ``user_expires_policy`` 非 NULL → 沿用 v2 联合校验;
    - ``selected=true`` 且 ``user_expires_policy=NULL`` → 接受 (决策 6 运行时 fallback
      到 binding, ⚙ 弹窗显式表达"沿用现存策略");

    不配套抛 ``BulkConfigInvalidPolicyError`` (controller 翻 400 ``invalid_policy``)。
    """
    for row in items:
        if not row.get("selected", False):
            continue
        policy = row.get("user_expires_policy")
        if policy is None:
            continue
        validate_policy_consistency(
            user_expires_policy=UserExpiresPolicy(policy),
            custom_days=row.get("custom_days"),
        )


class AppLoginBindingBulkConfigService:
    """App 级一键授权配置单表单实例的读写服务 (v3: 仅 ``selections``)。"""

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
        selections: dict[str, Any],
        updated_by: str,
        session: Session,
    ) -> AppLoginBindingBulkConfig:
        """存在 UPDATE、不存在 INSERT;并发首配置经唯一约束 + SAVEPOINT 收敛为重读更新。

        ``selections`` 是已经 Pydantic + service 校验过的 SelectionSettings 形状 blob
        (``{"version": 1, "items": [...]}``),service 直接落 JSONB。

        冻结列 (``default_expires_policy / custom_days / enabled``) 与 ``enabled_remote``
        不在 UPDATE 路径触碰 (契约 §12.3 + v3 决策 5);``enabled_remote`` 在 INSERT 时
        走 schema default False。
        """
        config = _select_for_update(tenant_id=tenant_id, app_id=app_id, session=session)
        if config is None:
            config = AppLoginBindingBulkConfig(
                tenant_id=tenant_id,
                app_id=app_id,
                # 冻结列占位:NOT NULL 且 schema 无 server_default,必须落值;
                # FOLLOW_COOKIE × custom_days=NULL 保持冻结初衷的自洽形态。
                default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                selections=selections,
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
                _apply_selections(config, selections=selections, updated_by=updated_by)
                session.flush()
        else:
            _apply_selections(config, selections=selections, updated_by=updated_by)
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


def _apply_selections(config: AppLoginBindingBulkConfig, *, selections: dict[str, Any], updated_by: str) -> None:
    config.selections = selections
    config.updated_by = updated_by

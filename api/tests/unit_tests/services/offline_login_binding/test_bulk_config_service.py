"""AppLoginBindingBulkConfigService 单测 (v2, TRD §9 / 契约 §12.1-§12.3)。

覆盖:
- ``get_by_app``: 存在返回、缺失返回 None、跨 tenant 不可见 (v1 的 ``require`` /
  ``BulkConfigMissingError`` 已随 ``bulk_config_missing`` wire code 下线)。
- ``upsert`` 缩容为 ``enabled_remote`` 单字段 (决策 9): 首次 INSERT (冻结列
  ``default_expires_policy`` 落 FOLLOW_COOKIE 占位, ``enabled_remote`` 按入参,
  允许写 True 并持久化)、二次 UPDATE 行 id 不变 + ``updated_by`` 刷新,
  冻结列不被 UPDATE 路径触碰 (契约 §12.3)。
- ``validate_policy_consistency`` 公用助手:bulk_authorize items 校验消费的
  联合规则 (policy=custom_days 时 custom_days ∈ [1, 90]; 否则必须为 None)。
- 并发首配置: 预检未命中 → INSERT 撞唯一约束 → SAVEPOINT 回退 → 重读改 UPDATE,
  最终收敛为单行 (唯一约束兜底验证)。

测试形态与同目录 ``test_service.py`` 一致: 真实 SQLite schema + ORM, 不 mock 持久层;
仅并发交织用 ``_select_for_update`` 的 stub 控制 "预检未命中" 时序 (白盒并发测试)。
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models.app_login_binding_bulk_config import AppLoginBindingBulkConfig
from models.offline_login_binding import UserExpiresPolicy
from services.offline_login_binding import bulk_config_service
from services.offline_login_binding.bulk_config_service import (
    AppLoginBindingBulkConfigService,
    BulkConfigInvalidPolicyError,
    validate_policy_consistency,
)

# ─────── 工具函数 ───────


def _tenant() -> str:
    return str(uuid4())


def _app() -> str:
    return str(uuid4())


def _row_count(session: Session, *, tenant_id: str, app_id: str) -> int:
    return session.execute(
        select(func.count())
        .select_from(AppLoginBindingBulkConfig)
        .where(
            AppLoginBindingBulkConfig.tenant_id == tenant_id,
            AppLoginBindingBulkConfig.app_id == app_id,
        )
    ).scalar_one()


# ─────── get_by_app ───────


class TestGetByApp:
    def test_returns_none_when_absent(self, sqlite_session: Session) -> None:
        assert (
            AppLoginBindingBulkConfigService.get_by_app(tenant_id=_tenant(), app_id=_app(), session=sqlite_session)
            is None
        )

    def test_cross_tenant_is_invisible(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=False,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        assert (
            AppLoginBindingBulkConfigService.get_by_app(tenant_id=_tenant(), app_id=app_id, session=sqlite_session)
            is None
        )


# ─────── upsert 基本语义 (v2: enabled_remote 单字段) ───────


class TestUpsert:
    def test_first_upsert_inserts_with_frozen_placeholder(self, sqlite_session: Session) -> None:
        """新行: 冻结列 ``default_expires_policy`` 落 FOLLOW_COOKIE 占位 (NOT NULL 且无
        server_default, 契约 §12.3), ``custom_days`` 为 NULL, schema 开关默认生效。"""
        tenant_id, app_id, actor = _tenant(), _app(), str(uuid4())
        config = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=True,  # 决策 9: 允许写 True
            updated_by=actor,
            session=sqlite_session,
        )
        sqlite_session.commit()
        sqlite_session.refresh(config)

        assert config.id  # init=False,insert_default 生成
        assert config.tenant_id == tenant_id
        assert config.app_id == app_id
        assert config.default_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE  # 冻结列占位值
        assert config.custom_days is None
        assert config.enabled is True  # schema server_default=true
        assert config.enabled_remote is True  # 活字段按入参持久化
        assert config.updated_by == actor
        assert config.created_at is not None
        assert config.updated_at is not None
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1

    def test_second_upsert_updates_switch_only_in_place(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        first = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=True,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        second_actor = str(uuid4())
        second = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=False,
            updated_by=second_actor,
            session=sqlite_session,
        )
        sqlite_session.commit()
        sqlite_session.refresh(second)

        assert second.id == first.id  # id 不变(单行 upsert,不产生第二条)
        assert second.enabled_remote is False
        assert second.updated_by == second_actor
        # 冻结列保持首行存量值, UPDATE 路径不触碰 (契约 §12.3)
        assert second.default_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE
        assert second.custom_days is None
        assert second.enabled is True
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1


# ─────── validate_policy_consistency 公用助手 (bulk_authorize items 校验复用) ───────


class TestValidatePolicyConsistency:
    @pytest.mark.parametrize("custom_days", [None, 0, -1, 91, 1000])
    def test_custom_days_policy_requires_valid_days(self, custom_days: int | None) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            validate_policy_consistency(
                user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
                custom_days=custom_days,
            )

    @pytest.mark.parametrize("custom_days", [1, 30, 90])
    def test_custom_days_policy_accepts_in_range_days(self, custom_days: int) -> None:
        validate_policy_consistency(
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=custom_days,
        )  # 不抛即通过

    def test_follow_cookie_rejects_custom_days(self) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            validate_policy_consistency(
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=30,
            )

    def test_follow_cookie_without_custom_days_accepted(self) -> None:
        validate_policy_consistency(
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
        )  # 不抛即通过


# ─────── 并发首配置:唯一约束 + SAVEPOINT 收敛 ───────


class TestConcurrentFirstUpsert:
    def test_integrity_error_falls_back_to_update(
        self, sqlite_session_factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tenant_id, app_id = _tenant(), _app()

        # 赢家:先提交一行(模拟对手事务已落库)
        winner_session = sqlite_session_factory()
        winner = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=False,
            updated_by="winner",
            session=winner_session,
        )
        winner_session.commit()
        winner_id = winner.id

        # 输家:预检 stub 返回 None(模拟其 SELECT 发起于赢家 COMMIT 之前),
        # INSERT 撞唯一约束 → SAVEPOINT 回退 → 真实重读 → 走 UPDATE 路径。
        real_select_for_update = bulk_config_service._select_for_update
        stale_reads = iter([None])

        def _raced_select(*, tenant_id, app_id, session):  # type: ignore[no-untyped-def]
            try:
                return next(stale_reads)
            except StopIteration:
                return real_select_for_update(tenant_id=tenant_id, app_id=app_id, session=session)

        monkeypatch.setattr(bulk_config_service, "_select_for_update", _raced_select)

        loser_session = sqlite_session_factory()
        loser_actor = str(uuid4())
        result = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            enabled_remote=True,
            updated_by=loser_actor,
            session=loser_session,
        )
        loser_session.commit()

        # 两个并发 PUT 收敛为同一行:不改建、返回赢家行的 id,开关按输家最新值更新
        assert result.id == winner_id
        assert result.enabled_remote is True
        assert result.updated_by == loser_actor
        assert _row_count(loser_session, tenant_id=tenant_id, app_id=app_id) == 1
        loser_session.close()
        winner_session.close()

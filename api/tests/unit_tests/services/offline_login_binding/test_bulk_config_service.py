"""AppLoginBindingBulkConfigService 单测 (app-bulk-login-binding 后端 TRD §3.2 / §8)。

覆盖(契约 §10 验证矩阵 "配置单测" 行):
- ``get_by_app`` / ``require``:存在返回、缺失返回 None / 抛 ``BulkConfigMissingError``、
  跨 tenant 不可见。
- ``upsert``:首次 INSERT(schema 默认 enabled=TRUE / enabled_remote=FALSE)、二次 UPDATE
  保持 id 不变。
- ``policy × custom_days`` 一致性防御层:四种不配套组合 + 上下界(1 / 90)边界。
- 并发首配置:预检未命中 → INSERT 撞唯一约束 → SAVEPOINT 回退 → 重读改 UPDATE,
  最终收敛为单行(唯一约束兜底验证)。

测试形态与同目录 ``test_service.py`` 一致:真实 SQLite schema + ORM,不 mock 持久层;
仅并发交织用 ``_select_for_update`` 的 stub 控制"预检未命中"时序(白盒并发测试)。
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
    BulkConfigMissingError,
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


# ─────── get / require ───────


class TestGetAndRequire:
    def test_get_by_app_returns_none_when_absent(self, sqlite_session: Session) -> None:
        assert (
            AppLoginBindingBulkConfigService.get_by_app(tenant_id=_tenant(), app_id=_app(), session=sqlite_session)
            is None
        )

    def test_require_raises_missing_when_absent(self, sqlite_session: Session) -> None:
        with pytest.raises(BulkConfigMissingError):
            AppLoginBindingBulkConfigService.require(tenant_id=_tenant(), app_id=_app(), session=sqlite_session)

    def test_require_returns_row_when_present(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        inserted = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        required = AppLoginBindingBulkConfigService.require(tenant_id=tenant_id, app_id=app_id, session=sqlite_session)
        assert required.id == inserted.id

    def test_cross_tenant_is_invisible(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        assert (
            AppLoginBindingBulkConfigService.get_by_app(tenant_id=_tenant(), app_id=app_id, session=sqlite_session)
            is None
        )


# ─────── upsert 基本语义 ───────


class TestUpsert:
    def test_first_upsert_inserts_with_schema_defaults(self, sqlite_session: Session) -> None:
        tenant_id, app_id, actor = _tenant(), _app(), str(uuid4())
        config = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            updated_by=actor,
            session=sqlite_session,
        )
        sqlite_session.commit()
        sqlite_session.refresh(config)

        assert config.id  # init=False,insert_default 生成
        assert config.tenant_id == tenant_id
        assert config.app_id == app_id
        assert config.default_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE
        assert config.custom_days is None
        assert config.enabled is True  # schema server_default=true
        assert config.enabled_remote is False  # schema server_default=false(ADR 决策 7 预留)
        assert config.updated_by == actor
        assert config.created_at is not None
        assert config.updated_at is not None
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1

    def test_second_upsert_updates_in_place(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        first = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        second_actor = str(uuid4())
        second = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            default_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=30,
            updated_by=second_actor,
            session=sqlite_session,
        )
        sqlite_session.commit()
        sqlite_session.refresh(second)

        assert second.id == first.id  # id 不变(单行 upsert,不产生第二条)
        assert second.default_expires_policy == UserExpiresPolicy.CUSTOM_DAYS
        assert second.custom_days == 30
        assert second.updated_by == second_actor
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1


# ─────── policy × custom_days 防御层 ───────


class TestPolicyConsistencyGuard:
    @pytest.mark.parametrize("custom_days", [None, 0, -1, 91, 1000])
    def test_custom_days_policy_requires_valid_days(self, custom_days: int | None, sqlite_session: Session) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            AppLoginBindingBulkConfigService.upsert(
                tenant_id=_tenant(),
                app_id=_app(),
                default_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
                custom_days=custom_days,
                updated_by=str(uuid4()),
                session=sqlite_session,
            )

    @pytest.mark.parametrize("custom_days", [1, 30, 90])
    def test_custom_days_policy_accepts_in_range_days(self, custom_days: int, sqlite_session: Session) -> None:
        config = AppLoginBindingBulkConfigService.upsert(
            tenant_id=_tenant(),
            app_id=_app(),
            default_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=custom_days,
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()
        assert config.custom_days == custom_days

    def test_follow_cookie_rejects_custom_days(self, sqlite_session: Session) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            AppLoginBindingBulkConfigService.upsert(
                tenant_id=_tenant(),
                app_id=_app(),
                default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=30,
                updated_by=str(uuid4()),
                session=sqlite_session,
            )

    def test_invalid_policy_combination_leaves_no_row(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), _app()
        with pytest.raises(BulkConfigInvalidPolicyError):
            AppLoginBindingBulkConfigService.upsert(
                tenant_id=tenant_id,
                app_id=app_id,
                default_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
                custom_days=None,
                updated_by=str(uuid4()),
                session=sqlite_session,
            )
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 0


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
            default_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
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
            default_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=7,
            updated_by=loser_actor,
            session=loser_session,
        )
        loser_session.commit()

        # 两个并发 PUT 收敛为同一行:不改建、返回赢家行的 id,策略按输家最新值更新
        assert result.id == winner_id
        assert result.default_expires_policy == UserExpiresPolicy.CUSTOM_DAYS
        assert result.custom_days == 7
        assert result.updated_by == loser_actor
        assert _row_count(loser_session, tenant_id=tenant_id, app_id=app_id) == 1
        loser_session.close()
        winner_session.close()

"""AppLoginBindingBulkConfigService 单测 (v3, TRD §9 / 契约 §12.1-§12.3 / v3 决策 5/6/7)。

v3 修订 (2026-11-04): ``upsert`` 活字段由 ``enabled_remote`` 切换为 ``selections``
(决策 7);``enabled_remote`` 字段保留 DDL 但代码不再读写(决策 5)。

覆盖:
- ``get_by_app``: 存在返回、缺失返回 None、跨 tenant 不可见。
- ``upsert``: 首次 INSERT 冻结列 ``default_expires_policy`` 落 FOLLOW_COOKIE 占位
  (契约 §12.3), ``selections`` blob 按入参持久化, ``enabled_remote`` 走 schema
  default False 不被代码路径触碰;二次 UPDATE 行 id 不变 + ``selections`` 整体
  替换 + ``updated_by`` 刷新, 冻结列(``default_expires_policy / enabled /
  enabled_remote``)不被 UPDATE 路径触碰。
- ``validate_row_selections`` (v3 决策 7):selected=true 行做 policy × custom_days
  联合校验;policy=NULL 接受(决策 6 fallback);selected=false 行不校验。
- ``validate_policy_consistency`` (v2 保留):被 bulk-authorize items 校验 +
  validate_row_selections 复用。
- 并发首配置: 预检未命中 → INSERT 撞唯一约束 → SAVEPOINT 回退 → 重读改 UPDATE,
  最终收敛为单行 (唯一约束兜底验证)。

测试形态与同目录 ``test_service.py`` 一致: 真实 SQLite schema + ORM, 不 mock 持久层;
仅并发交织用 ``_select_for_update`` 的 stub 控制 "预检未命中" 时序 (白盒并发测试)。
"""

from __future__ import annotations

from typing import Any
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
    validate_row_selections,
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


def _selections(*, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """测试用合法 SelectionSettings blob。"""
    return {"version": 1, "items": items if items is not None else [_selection_item()]}


def _selection_item(
    *,
    selected: bool = True,
    user_expires_policy: str | None = "follow_cookie",
    custom_days: int | None = None,
    tool_id: str | None = None,
) -> dict[str, Any]:
    """构造单行 selection;tool_id 缺省时自动生成。"""
    return {
        "scope_type": "service_api",
        "scope_id": str(uuid4()),
        "tool_id": tool_id or str(uuid4()),
        "registered_domain": "example.com",
        "declaration_type": "forward",
        "selected": selected,
        "user_expires_policy": user_expires_policy,
        "custom_days": custom_days,
    }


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
            selections=_selections(),
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        assert (
            AppLoginBindingBulkConfigService.get_by_app(tenant_id=_tenant(), app_id=app_id, session=sqlite_session)
            is None
        )


# ─────── upsert 基本语义 (v3: selections 单字段) ───────


class TestUpsert:
    def test_first_upsert_inserts_with_frozen_placeholder(self, sqlite_session: Session) -> None:
        """新行: 冻结列 ``default_expires_policy`` 落 FOLLOW_COOKIE 占位 (NOT NULL 且无
        server_default, 契约 §12.3), ``custom_days`` 为 NULL;``selections`` 按入参持久化;
        ``enabled_remote`` 走 schema default False,不被代码路径触碰 (决策 5)。"""
        tenant_id, app_id, actor = _tenant(), _app(), str(uuid4())
        expected_selections = _selections()
        config = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            selections=expected_selections,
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
        assert config.enabled_remote is False  # schema server_default=false;v3 决策 5 代码不写
        assert config.selections == expected_selections  # 活字段按入参持久化
        assert config.updated_by == actor
        assert config.created_at is not None
        assert config.updated_at is not None
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1

    def test_second_upsert_replaces_selections_atomically(self, sqlite_session: Session) -> None:
        """二次 UPDATE: selections blob 整体替换;行 id 不变;冻结列 + enabled_remote 不动。"""
        tenant_id, app_id = _tenant(), _app()
        first = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            selections=_selections(items=[_selection_item(tool_id="tool-a")]),
            updated_by=str(uuid4()),
            session=sqlite_session,
        )
        sqlite_session.commit()

        second_actor = str(uuid4())
        # 第二次保存时用户改 choices 并改 policy
        new_items = [_selection_item(
            tool_id="tool-b",
            selected=True,
            user_expires_policy="custom_days",
            custom_days=30,
        ), _selection_item(
            tool_id="tool-c",
            selected=False,
        )]
        new_selections = _selections(items=new_items)
        second = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            selections=new_selections,
            updated_by=second_actor,
            session=sqlite_session,
        )
        sqlite_session.commit()
        sqlite_session.refresh(second)

        assert second.id == first.id  # id 不变(单行 upsert,不产生第二条)
        assert second.selections == new_selections  # blob 整体替换
        assert second.selections["items"][0]["tool_id"] == "tool-b"
        assert second.updated_by == second_actor
        # 冻结列 + enabled_remote 保持首行存量值, UPDATE 路径不触碰 (契约 §12.3 / 决策 5)
        assert second.default_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE
        assert second.custom_days is None
        assert second.enabled is True
        assert second.enabled_remote is False
        assert _row_count(sqlite_session, tenant_id=tenant_id, app_id=app_id) == 1


# ─────── validate_policy_consistency 公用助手 ───────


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


# ─────── validate_row_selections (v3 决策 7) ───────


class TestValidateRowSelections:
    def test_empty_items_is_no_op(self) -> None:
        validate_row_selections([])  # 不抛即通过

    def test_selected_with_valid_policy_passes(self) -> None:
        validate_row_selections([_selection_item(
            selected=True, user_expires_policy="follow_cookie", custom_days=None,
        )])
        validate_row_selections([_selection_item(
            selected=True, user_expires_policy="custom_days", custom_days=30,
        )])

    def test_selected_with_null_policy_passes(self) -> None:
        """决策 6: policy=NULL 表「运行时 fallback 到 binding」,合法。"""
        validate_row_selections([_selection_item(
            selected=True, user_expires_policy=None, custom_days=None,
        )])

    def test_selected_with_invalid_custom_days_rejects(self) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            validate_row_selections([_selection_item(
                selected=True, user_expires_policy="custom_days", custom_days=0,
            )])

    def test_selected_with_policy_and_days_mismatch_rejects(self) -> None:
        with pytest.raises(BulkConfigInvalidPolicyError):
            validate_row_selections([_selection_item(
                selected=True, user_expires_policy="follow_cookie", custom_days=30,
            )])

    def test_unselected_rows_are_not_validated(self) -> None:
        """selected=false 的行允许 policy × custom_days 不一致(决策 7)。"""
        validate_row_selections([_selection_item(
            selected=False, user_expires_policy="follow_cookie", custom_days=30,
        )])

    def test_mixed_rows_only_validates_selected(self) -> None:
        validate_row_selections([
            _selection_item(selected=True, user_expires_policy="custom_days", custom_days=7),
            _selection_item(selected=False, user_expires_policy="follow_cookie", custom_days=99),  # 不校验
        ])


# ─────── 并发首配置:唯一约束 + SAVEPOINT 收敛 ───────


class TestConcurrentFirstUpsert:
    def test_integrity_error_falls_back_to_update(
        self, sqlite_session_factory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tenant_id, app_id = _tenant(), _app()

        # 赢家:先提交一行(模拟对手事务已落库)
        winner_session = sqlite_session_factory()
        winner_selections = _selections(items=[_selection_item(tool_id="tool-w")])
        winner = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            selections=winner_selections,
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
        loser_selections = _selections(items=[_selection_item(tool_id="tool-l")])
        result = AppLoginBindingBulkConfigService.upsert(
            tenant_id=tenant_id,
            app_id=app_id,
            selections=loser_selections,
            updated_by=loser_actor,
            session=loser_session,
        )
        loser_session.commit()

        # 两个并发 PUT 收敛为同一行:不改建、返回赢家行的 id,selections 按输家最新值替换
        assert result.id == winner_id
        assert result.selections == loser_selections
        assert result.updated_by == loser_actor
        assert _row_count(loser_session, tenant_id=tenant_id, app_id=app_id) == 1
        loser_session.close()
        winner_session.close()

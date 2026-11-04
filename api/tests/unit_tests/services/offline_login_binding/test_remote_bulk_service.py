"""remote_bulk_service.expand_selections_to_items 单测 (v3, TRD §9 / ADR 决策 6/7)。

覆盖 selections blob → ``BulkAuthorizeItem`` 展开的全部分支:

- **selected=false 行跳过** — 不进入展开结果;
- **行内 policy 直用** — selection 带显式 ``user_expires_policy`` 时直接用,不查
  binding 表(即使同名 binding 存在也以行内值为准);
- **policy=NULL fallback**(决策 6) — 行内 ``user_expires_policy=None`` 时回源
  ``offline_login_bindings`` 现存-policy + custom_days;
- **fallback 失败的死角**(service 模块 docstring 的防御性分支) —
  policy=NULL 且四元组 binding 不存在 → ``RemoteBulkSelectionError`` (controller
  翻 400 ``invalid_param``);
- **全部去勾 / items 缺省** — 展开结果为空 → ``RemoteBulkSelectionError``;
- **tenant 边界** — 别租户同四元组的 binding 不参与 fallback,即使存在也不命中。

真实 SQLite schema + ORM,不 mock 持久层;binding 表 ``_find_binding`` 的查询路径
依赖真实唯一键 (tenant_id, scope_type, scope_id, registered_domain),因此用真实
INSERT 行来测 fallback 命中与未命中两种结局。
"""

from __future__ import annotations

from time import time
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    UserExpiresPolicy,
)
from services.offline_login_binding.service import BulkAuthorizeItem
from services.offline_login_binding.remote_bulk_service import (
    RemoteBulkSelectionError,
    expand_selections_to_items,
)

# ─────── 工具函数 ───────


def _tenant() -> str:
    return str(uuid4())


def _new_app(tenant_id: str) -> App:
    return App(
        tenant_id=tenant_id,
        name=f"app-{uuid4().hex[:6]}",
        mode="agent-chat",
        icon="",
        enable_site=False,
        enable_api=False,
        max_active_requests=None,
    )


def _insert_binding(
    session: Session,
    *,
    tenant_id: str,
    scope_id: str,
    registered_domain: str,
    user_expires_policy: UserExpiresPolicy = UserExpiresPolicy.CUSTOM_DAYS,
    custom_days: int | None = 30,
) -> OfflineLoginBinding:
    """在 binding 表插一行,供决策 6 fallback 命中。

    service_api 行的应用层不变式是 ``scope_id == app_id``;测试只走 `_find_binding`
    四元组查询,因此 app_id 用 scope_id 填充即可,无需真实插 App 行。
    """
    now = int(time())
    binding = OfflineLoginBinding(
        tenant_id=tenant_id,
        app_id=scope_id,
        scope_type=OfflineLoginBindingScope.SERVICE_API,
        scope_id=scope_id,
        account_id=str(uuid4()),
        registered_domain=registered_domain,
        capture_source=CaptureSource.FORWARD,
        wrapped_capture="dGVzdCB3cmFwcGVkIGNhcHR1cmU=",  # 非敏感明文占位
        item_expires_at=now + 86400,
        effective_expires_at=now + 3600,
        user_expires_policy=user_expires_policy,
        custom_days=custom_days,
    )
    session.add(binding)
    session.flush()
    return binding


def _selection_row(
    *,
    scope_id: str,
    registered_domain: str,
    selected: bool = True,
    user_expires_policy: str | None = "follow_cookie",
    custom_days: int | None = None,
    tool_id: str | None = None,
) -> dict[str, Any]:
    return {
        "scope_type": "service_api",
        "scope_id": scope_id,
        "tool_id": tool_id or str(uuid4()),
        "registered_domain": registered_domain,
        "declaration_type": "forward",
        "selected": selected,
        "user_expires_policy": user_expires_policy,
        "custom_days": custom_days,
    }


def _selection_settings(*, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"version": 1, "items": items or []}


# ─────── selected 列过滤 ───────


class TestSelectedFiltering:
    def test_unselected_rows_are_skipped(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)
        selected_row = _selection_row(scope_id=app_id, registered_domain="a.example.com")
        unselected_row = _selection_row(
            scope_id=app_id, registered_domain="b.example.com", selected=False
        )

        items = expand_selections_to_items(
            app=app,
            tenant_id=tenant_id,
            selection_settings=_selection_settings(items=[unselected_row, selected_row]),
            session=sqlite_session,
        )

        assert len(items) == 1
        assert items[0].registered_domain == "a.example.com"

    def test_all_unselected_raises(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)

        with pytest.raises(RemoteBulkSelectionError, match="no selected rows"):
            expand_selections_to_items(
                app=app,
                tenant_id=tenant_id,
                selection_settings=_selection_settings(
                    items=[_selection_row(scope_id=app_id, registered_domain="a.com", selected=False)]
                ),
                session=sqlite_session,
            )


# ─────── 行内 policy 直用 ───────


class TestInlinePolicy:
    def test_inline_policy_used_without_binding_lookup(self, sqlite_session: Session) -> None:
        """行内 policy 非 NULL → 直接用,即使同四元组 binding 存在也不查不覆盖。"""
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)
        # 敌对:同四元组 binding 存在但 policy=custom_days+7,若被查到会覆盖,答案应当不一致
        _insert_binding(
            sqlite_session,
            tenant_id=tenant_id,
            scope_id=app_id,
            registered_domain="a.com",
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=7,
        )

        row = _selection_row(
            scope_id=app_id,
            registered_domain="a.com",
            user_expires_policy="follow_cookie",
            custom_days=None,
        )
        items = expand_selections_to_items(
            app=app,
            tenant_id=tenant_id,
            selection_settings=_selection_settings(items=[row]),
            session=sqlite_session,
        )

        assert len(items) == 1
        assert items[0].user_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE
        assert items[0].custom_days is None

    def test_returned_item_shape_is_bulk_authorize_item(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)
        scope_id = str(uuid4())
        tool_id = str(uuid4())
        row = _selection_row(
            scope_id=scope_id,
            registered_domain="a.com",
            user_expires_policy="custom_days",
            custom_days=45,
            tool_id=tool_id,
        )
        items = expand_selections_to_items(
            app=app,
            tenant_id=tenant_id,
            selection_settings=_selection_settings(items=[row]),
            session=sqlite_session,
        )

        assert len(items) == 1
        item = items[0]
        assert isinstance(item, BulkAuthorizeItem)
        assert item.scope_type == OfflineLoginBindingScope.SERVICE_API
        assert item.scope_id == scope_id
        assert item.tool_id == tool_id
        assert item.registered_domain == "a.com"
        assert item.declaration_type == "forward"
        assert item.user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS
        assert item.custom_days == 45


# ─────── 决策 6: policy=NULL fallback ───────


class TestPolicyFallback:
    def test_fallback_reads_existing_binding_policy(self, sqlite_session: Session) -> None:
        """policy=NULL + 四元组 binding 存在 → 带回 binding 的 policy 与 custom_days。"""
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)
        _insert_binding(
            sqlite_session,
            tenant_id=tenant_id,
            scope_id=app_id,
            registered_domain="a.com",
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=60,
        )

        row = _selection_row(
            scope_id=app_id, registered_domain="a.com", user_expires_policy=None, custom_days=None
        )
        items = expand_selections_to_items(
            app=app,
            tenant_id=tenant_id,
            selection_settings=_selection_settings(items=[row]),
            session=sqlite_session,
        )

        assert len(items) == 1
        assert items[0].user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS
        assert items[0].custom_days == 60

    def test_fallback_missing_binding_raises(self, sqlite_session: Session) -> None:
        """policy=NULL + 无 binding → 防御性 raise (controller 翻 400 invalid_param)。

        正常流不会走到这里(弹窗保存时前端总会带 policy);若出现说明 selections
        被手工篡改或跨版本漂移,宁可拒绝也不静默猜一个默认值。
        """
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)
        row = _selection_row(
            scope_id=app_id, registered_domain="a.com", user_expires_policy=None, custom_days=None
        )

        with pytest.raises(RemoteBulkSelectionError, match="no policy override and no existing binding"):
            expand_selections_to_items(
                app=app,
                tenant_id=tenant_id,
                selection_settings=_selection_settings(items=[row]),
                session=sqlite_session,
            )

    def test_fallback_does_not_cross_tenant(self, sqlite_session: Session) -> None:
        """决策 6 fallback 严守 tenant 边界:别租户同四元组 binding 不被命中。"""
        tenant_id = _tenant()
        other_tenant_id = _tenant()
        app_id = str(uuid4())
        app = _new_app(tenant_id)
        # 别租户下同四元组 scope_id 有 binding 行
        _insert_binding(
            sqlite_session,
            tenant_id=other_tenant_id,
            scope_id=app_id,
            registered_domain="a.com",
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=30,
        )

        row = _selection_row(
            scope_id=app_id, registered_domain="a.com", user_expires_policy=None, custom_days=None
        )
        with pytest.raises(RemoteBulkSelectionError, match="no policy override and no existing binding"):
            expand_selections_to_items(
                app=app,
                tenant_id=tenant_id,
                selection_settings=_selection_settings(items=[row]),
                session=sqlite_session,
            )


# ─────── 空展开兜底 ───────


class TestEmptyExpansion:
    def test_empty_items_raises(self, sqlite_session: Session) -> None:
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)

        with pytest.raises(RemoteBulkSelectionError, match="no selected rows"):
            expand_selections_to_items(
                app=app,
                tenant_id=tenant_id,
                selection_settings=_selection_settings(items=[]),
                session=sqlite_session,
            )

    def test_missing_items_key_raises(self, sqlite_session: Session) -> None:
        """selections blob 里无 ``items`` 键(版本漂移的损坏形态)→ 兜底 raise。"""
        tenant_id, app_id = _tenant(), str(uuid4())
        app = _new_app(tenant_id)

        with pytest.raises(RemoteBulkSelectionError, match="no selected rows"):
            expand_selections_to_items(
                app=app,
                tenant_id=tenant_id,
                selection_settings={"version": 1},
                session=sqlite_session,
            )

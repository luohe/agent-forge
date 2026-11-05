"""Scope 级一键授权的 items 展开 (app-remote-login-binding v3.5)。

v3.5 方向调整:取消 ⚙ 设置弹窗与 ``app_login_binding_bulk_config.selections``
持久化,一键授权改为**按 scope 粒度**(Service API 一个按钮、Trigger 一个
按钮)。本模块把指定 scope 下当前全部 eligibility 行展开成
``BulkAuthorizeItem`` 列表;不执行捕获、不写 binding —— 捕获一律交给
``OfflineLoginBindingService.bulk_authorize``(传输解耦)。

行内过期策略(v3.5 决策):

- binding 已存在 → 沿用其 ``user_expires_policy / custom_days``(一键授权是
  重捕获,不重置用户原有策略选择);
- binding 不存在 → ``follow_cookie``(最保守默认)。

console 按钮端点与远程 ``olb-`` 端点共用本模块,保证两条入口语义一致。

红线 (B5.6):本模块只为 eligibility 计算接收 cookies,不落任何敏感明文;
审计 metadata 只含结构化字段。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy.orm import Session

# 同包私有符号复用: ``_list_eligibility_all_scopes`` / ``_BulkRowInput`` 是
# bulk_authorize 的同一条展开路径,自建第二份会引入语义漂移。
from models.model import App
from models.offline_login_binding import OfflineLoginBindingScope, UserExpiresPolicy
from services.offline_login_binding.service import (
    BulkAuthorizeItem,
    OfflineLoginBindingError,
    _BulkRowInput,
    _list_eligibility_all_scopes,
)

logger = logging.getLogger(__name__)


class ScopeBulkItemsError(OfflineLoginBindingError):
    """展开后为空 — scope 下没有任何可授权行;controller 翻 400 ``invalid_param``。"""


def build_scope_bulk_items(
    *,
    app: App,
    tenant_id: str,
    cookies: Mapping[str, str],
    scope_type: OfflineLoginBindingScope,
    session: Session,
    desired_config_loader: Callable[..., Any] | None = None,
) -> list[BulkAuthorizeItem]:
    """把 ``scope_type`` 段当前 eligibility 行展开成 ``BulkAuthorizeItem`` 列表。

    空展开(scope 下无任何 x-login-* 声明工具)→ ``ScopeBulkItemsError``。
    定位字段全部来自真实 eligibility 展开,不接受调用方输入;``bulk_authorize``
    内部还会对同一份展开结果做二次比对,防御跨调用漂移。
    """
    rows = _list_eligibility_all_scopes(
        tenant_id=tenant_id,
        app=app,
        cookies=cookies,
        session=session,
        desired_config_loader=desired_config_loader,
        scope_filter=scope_type,
    )
    items = [_row_to_item(row) for row in rows]
    if not items:
        raise ScopeBulkItemsError(f"no eligible rows for scope={scope_type.value}")

    logger.info(
        "scope bulk items expanded: tenant_id=%s app_id=%s scope_type=%s rows=%d",
        tenant_id,
        app.id,
        scope_type.value,
        len(items),
    )
    return items


def _row_to_item(row: _BulkRowInput) -> BulkAuthorizeItem:
    """eligibility 行 → 授权项;policy 决策:有 binding 沿用、binding 缺失走 follow_cookie。"""
    binding = row.current_binding
    if binding is not None:
        policy = binding.user_expires_policy
        # 存量脏数据防御 (老 PATCH/selections 时代可写入 follow_cookie + custom_days 非空):
        # follow_cookie 下 custom_days 是死值, ``_compute_effective_expires_at`` 本就忽略;
        # 原样带出会撞 ``validate_policy_consistency`` 让整批授权 400 ``invalid_policy``。
        custom_days = binding.custom_days if policy is UserExpiresPolicy.CUSTOM_DAYS else None
    else:
        policy = UserExpiresPolicy.FOLLOW_COOKIE
        custom_days = None
    return BulkAuthorizeItem(
        scope_type=row.scope_type,
        scope_id=row.scope_id,
        tool_id=row.tool_id,
        registered_domain=row.registered_domain,
        declaration_type=row.declaration_type,
        user_expires_policy=policy,
        custom_days=custom_days,
    )

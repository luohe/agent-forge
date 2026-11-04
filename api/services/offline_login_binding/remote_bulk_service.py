"""远程 bulk 授权 service adapter (v3 决策 6/7)。

仅把 console ⚙ 弹窗持久化的 ``app_login_binding_bulk_config.selections`` 展开成
``BulkAuthorizeItem`` 列表;不执行捕获、不写 binding —— 捕获一律交给
``OfflineLoginBindingService.bulk_authorize``(决策 7 传输解耦兑现)。

红线 (B5.6):本模块不收 cookies、不落任何敏感明文;审计 metadata 只含结构化字段。
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.model import App
from models.offline_login_binding import OfflineLoginBinding, OfflineLoginBindingScope, UserExpiresPolicy
from services.offline_login_binding.service import BulkAuthorizeItem, OfflineLoginBindingError

logger = logging.getLogger(__name__)


class RemoteBulkSelectionError(OfflineLoginBindingError):
    """selections blob 展开失败 — controller 翻 400 ``invalid_param``。

    两类触发:

    - **展开后为空** — selections 存在但每行 ``selected=false``;管理员在 ⚙ 弹窗
      保存过一个全去勾的状态,远程调用等义于"什么也不想授权"(决策 4 在远程的
      对应物:items 必须至少 1 项)。
    - **行无 policy 覆盖且 binding 不存在** — 决策 6 fallback 的死角。正常流不会
      出现(弹窗保存时前端总会填 policy),防御性 raise;若出现说明 selections
      被手工篡改或跨版本漂移。
    """


def expand_selections_to_items(
    *,
    app: App,
    tenant_id: str,
    selection_settings: dict[str, Any],
    session: Session,
) -> list[BulkAuthorizeItem]:
    """把 ``selections`` JSONB blob 展开成 ``BulkAuthorizeItem`` 列表。

    展开规则(决策 6):

    - ``selected=false`` 的行跳过;
    - 行内 ``user_expires_policy`` 非 NULL → 直接使用其 ``policy × custom_days``;
    - 行内 ``user_expires_policy`` NULL → 回源 ``offline_login_bindings`` 现存
      policy(决策 6 的「运行时 fallback 到 binding」);binding 行不存在 →
      ``RemoteBulkSelectionError``;
    - 展开后 items 为空 → ``RemoteBulkSelectionError``。

    定位字段来自 selections 的行内快照,不做二次信任 —— 与 console v2 端点同语义,
    真正的 eligibility 校验仍在 ``bulk_authorize`` 内进行(不命中 → 400 invalid_param)。
    """
    rows = selection_settings.get("items") or []
    items: list[BulkAuthorizeItem] = []

    for row in rows:
        if not row.get("selected", False):
            continue

        scope_type = OfflineLoginBindingScope(row["scope_type"])
        user_policy = row.get("user_expires_policy")
        custom_days = row.get("custom_days")

        if user_policy is None:
            binding = _find_binding(
                tenant_id=tenant_id,
                scope_type=scope_type,
                scope_id=row["scope_id"],
                registered_domain=row["registered_domain"],
                session=session,
            )
            if binding is None:
                raise RemoteBulkSelectionError(
                    f"selection row has no policy override and no existing binding (tool_id={row['tool_id']})"
                )
            user_policy = binding.user_expires_policy.value
            custom_days = binding.custom_days

        items.append(
            BulkAuthorizeItem(
                scope_type=scope_type,
                scope_id=row["scope_id"],
                tool_id=row["tool_id"],
                registered_domain=row["registered_domain"],
                declaration_type=row["declaration_type"],
                user_expires_policy=UserExpiresPolicy(user_policy),
                custom_days=custom_days,
            )
        )

    if not items:
        raise RemoteBulkSelectionError("Bulk selection has no selected rows")

    logger.info(
        "remote bulk selection expanded: tenant_id=%s app_id=%s selected_rows=%d",
        tenant_id,
        app.id,
        len(items),
    )
    return items


def _find_binding(
    *,
    tenant_id: str,
    scope_type: OfflineLoginBindingScope,
    scope_id: str,
    registered_domain: str,
    session: Session,
) -> OfflineLoginBinding | None:
    """按 binding 表唯一键 (tenant, scope, domain) 回查现存行(决策 6 fallback)。"""
    return session.scalar(
        select(OfflineLoginBinding)
        .where(
            OfflineLoginBinding.tenant_id == tenant_id,
            OfflineLoginBinding.scope_type == scope_type,
            OfflineLoginBinding.scope_id == scope_id,
            OfflineLoginBinding.registered_domain == registered_domain,
        )
        .limit(1)
    )

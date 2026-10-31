"""``AccountService.logout`` 级联 revoke ``offline_login_bindings`` (决策 6 + 决策 8)。

由 trigger 版改名而来(service-api ADR 决策 6):WHERE 只含
``account_id + status``,与 scope 无关——一次级联天然覆盖 trigger /
service_api 等全部脱机入口的 binding,零新逻辑。

调用链: ``AccountService.logout`` → ``cascade_revoke_offline_login_bindings.delay``
→ 批量把 ``(account_id, status=ACTIVE)`` 命中的 binding 标记为
``REVOKED`` + ``revoked_reason=LOGOUT``。

**Task payload 白名单** (决策 8): 仅允许 ``account_id: str``; 任何多余字段在
Pydantic 校验时直接被拒 (``extra='forbid'``)。明文 (cookie / token / items)
**绝不** 进入 Celery payload / args / kwargs / 日志 keyword。

**失败语义**: 批量 revoke 失败时记 ``logger.exception``,整个 task 不向上 raise
(logout 是非关键路径)。
"""

from __future__ import annotations

import logging
from typing import Any, cast

from celery import shared_task
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import update
from sqlalchemy.engine import CursorResult

from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models.offline_login_binding import (
    OfflineLoginBinding,
    OfflineLoginBindingStatus,
    RevokedReason,
)

logger = logging.getLogger(__name__)


class CascadeRevokePayload(BaseModel):
    """Task payload 白名单模型 (决策 8): 仅允许 ``account_id``。

    Celery ``.delay(...)`` 走参数位置即 ``account_id``; 即便如此, 仍走
    Pydantic 校验防意外注入敏感字段。
    """

    model_config = ConfigDict(extra="forbid")

    account_id: str


@shared_task(queue="dataset")
def cascade_revoke_offline_login_bindings(account_id: str) -> dict[str, Any]:
    """批量撤销 account 名下所有 active offline_login_bindings(跨全部 scope)。

    Args:
        account_id: 账号 UUID 字符串 (唯一允许字段)。

    Returns:
        ``{"revoked": int, "skipped": int, "account_id": str}``
        - ``revoked``: 实际被标记为 REVOKED 的 binding 数
        - ``skipped``: 已经处于 REVOKED 终态, 重复 revoke 时跳过的行数
    """
    try:
        payload = CascadeRevokePayload.model_validate({"account_id": account_id})
    except ValidationError:
        logger.exception(
            "cascade_revoke_offline_login_bindings invalid payload account_id=%s",
            account_id,
        )
        return {"revoked": 0, "skipped": 0, "account_id": account_id}

    revoked_count = 0
    skipped_count = 0
    try:
        with session_factory.create_session() as session:
            now = naive_utc_now()
            # 直接走 SQL UPDATE 批量翻转 (不会逐行 fetch wrapped_capture 明文)。
            stmt = (
                update(OfflineLoginBinding)
                .where(
                    OfflineLoginBinding.account_id == payload.account_id,
                    OfflineLoginBinding.status == OfflineLoginBindingStatus.ACTIVE,
                )
                .values(
                    status=OfflineLoginBindingStatus.REVOKED,
                    revoked_at=now,
                    revoked_reason=RevokedReason.LOGOUT,
                )
            )
            cursor = cast(CursorResult, session.execute(stmt))
            revoked_count = int(cursor.rowcount or 0)
            session.commit()
    except Exception:
        logger.exception(
            "cascade_revoke_offline_login_bindings failed account_id=%s",
            payload.account_id,
        )
        return {"revoked": revoked_count, "skipped": skipped_count, "account_id": payload.account_id}

    logger.info(
        "cascade_revoke_offline_login_bindings done account_id=%s revoked=%d skipped=%d",
        payload.account_id,
        revoked_count,
        skipped_count,
    )
    return {"revoked": revoked_count, "skipped": skipped_count, "account_id": payload.account_id}

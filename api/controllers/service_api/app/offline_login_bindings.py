"""POST /v1/login-bindings/<api_token_id>/<scope> — 远程按 scope 一键授权 (v3.5)。

凭证: ``api_token.id`` (UUIDv4) — path 内嵌,与 webhook URL 模式一致 (``/triggers/webhook/<webhook_id>``);
token 本体不再出现在 URL 上,``Authorization: Bearer`` header 链路下线 (决策 1 调整)。
service-api 域下 ``login-bindings`` 仅此一种 UUID 形态(绑定 CRUD 均在 console 侧),
故 UUID 无歧义,不再额外加资源段。
**不走 ``ApiTokenCache``** — 60 次/分/App 调用频率下 DB 压力可接受,删除 key 立即生效。

v3.5 方向调整:``app_login_binding_bulk_config.selections`` 设置链路整体下线,
items 由 server 按 scope 从当前 eligibility 实时展开 (``scope_bulk_items``),
与 console 按钮端点共享同一展开模块。

URL 例: ``POST …/v1/login-bindings/<uuid>/service-api``;scope 仅取 ``service-api`` / ``triggers``。

输入:
- ``Cookie:`` header (决策 2) — cookies 仅本调用栈存活,不落 log / PG / Redis (B5.6 红线);
- **无 request body**。

错误契约(决策 1/3/9/10/11,wire code 由类名 snake_case 推导,不复用 ``*Error`` 后缀):
- ``400 invalid_param`` — Cookie 头空 / scope 下无可授权行 / 未知 scope slug
- ``403 forbidden_operator`` — token 无 ``created_by`` 或 owner Account 不存在 (决策 11)
- ``429 rate_limit_exceeded`` — 60 次/分/App 超顶,带 ``Retry-After: 60``
- ``401 unauthorized`` — ``api_token_id`` 不存在或非 olb 类型(werkzeug 默认形态)

审计日志: 一行 ``event=remote_bulk_authorize`` + 结构化 metadata (tenant_id /
app_id / api_token_id_prefix = id[:12] / operator_account_id / counts /
duration_ms / result),不落完整 token / cookies / items (PRD US-8 / B5.6)。
"""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import UUID, uuid4

from flask import request
from flask_restx import Resource
from sqlalchemy import select
from sqlalchemy.orm import Session
from werkzeug.exceptions import Unauthorized

from controllers.service_api import service_api_ns
from controllers.service_api.app.error import (
    ForbiddenOperator,
    InvalidParam,
    RateLimitExceeded,
)
from core.db import session_factory
from extensions.ext_redis import redis_client
from models.account import Account
from models.enums import ApiTokenType
from models.model import ApiToken, App
from models.offline_login_binding import OfflineLoginBindingScope
from services.api_token_service import record_token_usage
from services.offline_login_binding.scope_bulk_items import (
    ScopeBulkItemsError,
    build_scope_bulk_items,
)
from services.offline_login_binding.service import BulkAuthorizeResult, OfflineLoginBindingService

logger = logging.getLogger(__name__)


# ─────── Rate limit (决策 10: 60 次/分/App) ───────

_RATE_LIMIT_COUNT = 60
_RATE_LIMIT_WINDOW_SECONDS = 60
_RATE_LIMIT_KEY_TTL_SECONDS = 120


def _validate_olb_key_by_id(*, api_token_id: UUID, session: Session) -> ApiToken:
    """按 path 内 ``api_token.id`` 直查 DB (不走 ApiTokenCache) — 删除立即可见。

    id 不存在或类型不是 ``offline_login_binding`` → ``Unauthorized`` (werkzeug
    默认 401);外部不再区分 ``forbidden_token_type``,统一 401 语义。
    """
    api_token = session.scalar(
        select(ApiToken)
        .where(ApiToken.id == str(api_token_id), ApiToken.type == ApiTokenType.OFFLINE_LOGIN_BINDING)
        .limit(1)
    )
    if api_token is None:
        raise Unauthorized("Invalid management key id")
    record_token_usage(api_token.token, "offline_login_binding")
    return api_token


def _load_app(*, api_token: ApiToken, session: Session) -> App:
    """按 ``api_token.app_id`` 反查 App (信任 ApiToken 自身归属链,决策 1)。"""
    app_model = session.scalar(select(App).where(App.id == api_token.app_id).limit(1))
    if app_model is None:
        raise Unauthorized("Invalid API token")
    return app_model


def _check_rate_limit(*, app_id: str) -> None:
    """Redis ZSET 滑窗,60 次/分/App (决策 10);超限 → 429 + Retry-After: 60。

    key 形状 ``olb_bulk_rate_limit:{app_id}``,TTL 120s;单 ZSET 成员是 uuid,
    避免同毫秒并发请求互相覆盖。
    """
    key = f"olb_bulk_rate_limit:{app_id}"
    now_ms = int(time.time() * 1000)
    window_start_ms = now_ms - _RATE_LIMIT_WINDOW_SECONDS * 1000
    pipe = redis_client.pipeline()
    pipe.zremrangebyscore(key, 0, window_start_ms)
    pipe.zcard(key)
    pipe.zadd(key, {str(uuid4()): now_ms})
    pipe.expire(key, _RATE_LIMIT_KEY_TTL_SECONDS)
    _, count, _, _ = pipe.execute()
    if count >= _RATE_LIMIT_COUNT:
        exc = RateLimitExceeded()
        exc.headers = {"Retry-After": str(_RATE_LIMIT_WINDOW_SECONDS)}
        raise exc


def _request_cookies_dict() -> dict[str, str]:
    """提取请求 Cookie dict (决策 2);与 console 同形 helper,模块独立不复用。"""
    return {str(k): str(v) for k, v in (request.cookies or {}).items()}


def _load_key_owner(*, api_token: ApiToken, session: Session) -> Account:
    """决策 11: ``created_by`` 必须存在且指向现存 Account,否则 403 ``forbidden_operator``。"""
    if api_token.created_by is None:
        raise ForbiddenOperator("token missing created_by — issued before v3?")
    account = session.get(Account, api_token.created_by)
    if account is None:
        raise ForbiddenOperator("olb- key owner no longer exists")
    return account


def _serialize_remote_bulk_result(result: BulkAuthorizeResult) -> dict[str, Any]:
    """与 console ``_serialize_bulk_result`` 同形状 (契约 §4.2);Service API 模块
    独立不复用 console helper (TRD §3.5.8)。"""
    return {
        "summary": {
            "total_rows": result.total_rows,
            "succeeded": len(result.succeeded),
            "failed": len(result.failed),
            "duration_ms": result.duration_ms,
        },
        "succeeded": [
            {
                "scope_type": r.scope_type.value,
                "scope_id": r.scope_id,
                "tool_id": r.tool_id,
                "tool_title": r.tool_title,
                "registered_domain": r.registered_domain,
                "binding_id": r.binding_id,
                "effective_expires_at": r.effective_expires_at,
            }
            for r in result.succeeded
        ],
        "failed": [
            {
                "scope_type": r.scope_type.value,
                "scope_id": r.scope_id,
                "tool_id": r.tool_id,
                "tool_title": r.tool_title,
                "registered_domain": r.registered_domain,
                "reason_code": r.reason_code,
                "message": r.message,
            }
            for r in result.failed
        ],
    }


def _run_remote_bulk_authorize(
    *, api_token_id: UUID, scope_type: OfflineLoginBindingScope
) -> tuple[dict[str, Any], int]:
    """两个 scope 远程端点共享的 thin handler。"""
    started = time.monotonic()
    with session_factory.create_session() as session:
        api_token = _validate_olb_key_by_id(api_token_id=api_token_id, session=session)
        app_model = _load_app(api_token=api_token, session=session)
        _check_rate_limit(app_id=app_model.id)  # 429 + Retry-After

        cookies = _request_cookies_dict()
        if not cookies:
            raise InvalidParam("Cookie header must be provided")  # 400 invalid_param
        account = _load_key_owner(api_token=api_token, session=session)  # 403 forbidden_operator

        tenant_id = str(api_token.tenant_id)
        try:
            items = build_scope_bulk_items(
                app=app_model,
                tenant_id=tenant_id,
                cookies=cookies,
                scope_type=scope_type,
                session=session,
            )
        except ScopeBulkItemsError as e:
            raise InvalidParam(str(e)) from e

        result = OfflineLoginBindingService.bulk_authorize(
            app=app_model,
            tenant_id=tenant_id,
            account=account,
            cookies=cookies,
            items=items,
            session=session,
        )
        session.commit()

    duration_ms = int((time.monotonic() - started) * 1000)
    # B5.6 红线: 不落完整 token / cookies / items,仅结构化 metadata
    logger.info(
        "event=remote_bulk_authorize tenant_id=%s app_id=%s api_token_id_prefix=%s "
        "operator_account_id=%s scope_type=%s items_count=%d succeeded_count=%d failed_count=%d "
        "duration_ms=%d result=%s",
        tenant_id,
        app_model.id,
        str(api_token.id)[:12],
        account.id,
        scope_type.value,
        result.total_rows,
        len(result.succeeded),
        len(result.failed),
        duration_ms,
        "ok" if not result.failed else "partial_failed",
    )
    return _serialize_remote_bulk_result(result), 200


_SCOPE_BY_SLUG: dict[str, OfflineLoginBindingScope] = {
    "service-api": OfflineLoginBindingScope.SERVICE_API,
    "triggers": OfflineLoginBindingScope.TRIGGER,
}


@service_api_ns.route("/login-bindings/<uuid:api_token_id>/<string:scope_slug>")
class OfflineLoginBindingKeyBulkAuthorizeApi(Resource):
    """远程一键授权 (v3.5) — ``api_token.id`` 作为 path 凭证 (webhook 模式)。

    scope 段仅取 ``service-api`` / ``triggers``,其余 → ``400 invalid_param``。
    """

    @service_api_ns.doc("remote_bulk_authorize_login_bindings")
    def post(self, api_token_id: UUID, scope_slug: str) -> tuple[dict[str, Any], int]:
        scope_type = _SCOPE_BY_SLUG.get(scope_slug)
        if scope_type is None:
            raise InvalidParam(f"Unknown bulk-authorize scope: {scope_slug}")
        return _run_remote_bulk_authorize(api_token_id=api_token_id, scope_type=scope_type)

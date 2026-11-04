"""POST /v1/login-bindings/manage/bulk-authorize — 远程一键授权 (v3, TRD §3.5)。

凭证: ``olb-{24}`` (决策 1),``Authorization: Bearer`` header 携带,**不走
``ApiTokenCache``** — 60 次/分/App 调用频率下 DB 压力可接受,删除 key 立即生效。

输入:
- ``Cookie:`` header (决策 2) — cookies 仅本调用栈存活,不落 log / PG / Redis (B5.6 红线);
- **无 request body** — items 由 server 从 ``app_login_binding_bulk_config.selections``
  展开 (决策 7),客户端不重复传。

错误契约(决策 1/3/4/9/10/11,wire code 由类名 snake_case 推导,不复用
``*Error`` 后缀):
- ``401 forbidden_token_type`` — token 存在但 type != offline_login_binding
- ``404 bulk_selection_not_found`` — ``selections`` 为 NULL (决策 9)
- ``400 invalid_param`` — Cookie 头空 / selections blob 展开失败
- ``403 forbidden_operator`` — token 无 ``created_by`` 或 owner Account 不存在 (决策 11)
- ``429 rate_limit_exceeded`` — 60 次/分/App 超顶,带 ``Retry-After: 60``
- ``401 unauthorized`` — Bearer 缺失 / 非法 / token 不存在(werkzeug 默认形态)

审计日志: 一行 ``event=remote_bulk_authorize`` + 结构化 metadata (tenant_id /
app_id / api_token_id_prefix = token[:12] / operator_account_id / counts /
duration_ms / result),不落完整 token / cookies / items (PRD US-8 / B5.6)。
"""

from __future__ import annotations

import logging
import time
from typing import Any
from uuid import uuid4

from flask import request
from flask_restx import Resource
from sqlalchemy import select
from sqlalchemy.orm import Session
from werkzeug.exceptions import Unauthorized

from controllers.service_api import service_api_ns
from controllers.service_api.app.error import (
    BulkSelectionNotFound,
    ForbiddenOperator,
    ForbiddenTokenType,
    InvalidParam,
    RateLimitExceeded,
)
from core.db import session_factory
from extensions.ext_redis import redis_client
from models.account import Account
from models.enums import ApiTokenType
from models.model import ApiToken, App
from services.api_token_service import record_token_usage
from services.offline_login_binding.bulk_config_service import AppLoginBindingBulkConfigService
from services.offline_login_binding.remote_bulk_service import (
    RemoteBulkSelectionError,
    expand_selections_to_items,
)
from services.offline_login_binding.service import BulkAuthorizeResult, OfflineLoginBindingService

logger = logging.getLogger(__name__)


# ─────── Rate limit (决策 10: 60 次/分/App) ───────

_RATE_LIMIT_COUNT = 60
_RATE_LIMIT_WINDOW_SECONDS = 60
_RATE_LIMIT_KEY_TTL_SECONDS = 120


def _validate_olb_token(*, session: Session) -> ApiToken:
    """直查 DB (不走 ApiTokenCache) — 低频路径下 DB 压力可接受,删除立即可见。

    Bearer 形态缺失/非法 → ``Unauthorized`` (werkzeug 默认 401);token 不存在 →
    ``Unauthorized``;token 类型非 olb → ``ForbiddenTokenType`` (401
    ``forbidden_token_type``,决策 1)。
    """
    auth_header = request.headers.get("Authorization")
    if not auth_header or " " not in auth_header:
        raise Unauthorized("Authorization header must be provided and start with 'Bearer'")
    scheme, token = auth_header.split(None, 1)
    if scheme.lower() != "bearer":
        raise Unauthorized("Authorization scheme must be 'Bearer'")
    api_token = session.scalar(select(ApiToken).where(ApiToken.token == token).limit(1))
    if api_token is None:
        raise Unauthorized("Invalid API token")
    if api_token.type != ApiTokenType.OFFLINE_LOGIN_BINDING:
        raise ForbiddenTokenType()
    record_token_usage(token, "offline_login_binding")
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
    """提取请求 Cookie dict (决策 2);与 console v2 同形 helper,模块独立不复用。"""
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


@service_api_ns.route("/login-bindings/manage/bulk-authorize")
class OfflineLoginBindingBulkAuthorizeApi(Resource):
    """远程一键授权端点 (v3, 决策 7 传输解耦兑现) — 展开 selections → bulk_authorize。"""

    @service_api_ns.doc("remote_bulk_authorize_login_bindings")
    def post(self):
        started = time.monotonic()
        with session_factory.create_session() as session:
            api_token = _validate_olb_token(session=session)  # 401 forbidden_token_type
            app_model = _load_app(api_token=api_token, session=session)
            _check_rate_limit(app_id=app_model.id)  # 429 + Retry-After

            cookies = _request_cookies_dict()
            if not cookies:
                raise InvalidParam("Cookie header must be provided")  # 400 invalid_param
            account = _load_key_owner(api_token=api_token, session=session)  # 403 forbidden_operator

            tenant_id = str(api_token.tenant_id)
            config = AppLoginBindingBulkConfigService.get_by_app(
                tenant_id=tenant_id, app_id=app_model.id, session=session
            )
            if config is None or config.selections is None:
                raise BulkSelectionNotFound()  # 404 bulk_selection_not_found (决策 9)

            try:
                items = expand_selections_to_items(
                    app=app_model,
                    tenant_id=tenant_id,
                    selection_settings=config.selections,
                    session=session,
                )
            except RemoteBulkSelectionError as e:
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
            "operator_account_id=%s items_count=%d succeeded_count=%d failed_count=%d "
            "duration_ms=%d result=%s",
            tenant_id,
            app_model.id,
            api_token.token[:12],
            account.id,
            result.total_rows,
            len(result.succeeded),
            len(result.failed),
            duration_ms,
            "ok" if not result.failed else "partial_failed",
        )
        return _serialize_remote_bulk_result(result), 200

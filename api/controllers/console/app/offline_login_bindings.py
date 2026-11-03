"""Console endpoints for Service API 脱机登录态绑定 (scope='service_api', M2)。

端点形态镜像 ``trigger_login_bindings.py`` (trigger 面板), 差异仅三处:

1. **scope 固定**: ``scope_type='service_api'``, ``scope_id = app.id``
   (Service API 登录态绑定不变式, ADR 决策 1)。
2. **role**: eligibility / capture 的声明源取 ``load_desired_config(PUBLISHED)``
   — Service API 消费的就是发布态配置; trigger 面板 PREVIEW 不动 (TRD §6)。
3. **响应序列化**: 行带 ``scope_type`` / ``scope_id`` 键, **无** ``trigger_id`` 键
   (trigger 面板的 ``trigger_id`` 回填契约与本文档无关)。

错误协议与 trigger 面板完全一致 (契约 §4.3):

- ``BindingConflictError`` → 409 ``{"error": "already_exists"}``
- ``DeclarationNotFoundError`` → 400 ``{"error": "invalid_input"}``
- ``MissingCookieError`` → 400 ``{"error": "missing_cookie", "cookie_name": ...}``
- ``PreviewNotFoundError`` → 400 ``{"error": "invalid_input"}``
- 其他 ``OfflineLoginBindingError`` → 500 ``{"error": "internal"}``
- 资源不存在 / 跨 tenant / 跨 app / 跨 scope → 404 (资源隐藏)

**Payload 边界(决策 5.5)**: 创建/更新模型 ``extra="forbid"``, 绝不允许
``user_credentials``; 明文 (cookie / token) 只在请求内存, 不进日志与 PG 明文列。

**App 级选择式一键授权 (app-bulk-login-binding v2, 后端 TRD §9 / 契约 §12.2)**:

``POST /apps/<uuid:app_id>/offline-login-bindings/bulk-authorize`` 按 payload
``items`` 指定的每个 (scope, domain, tool) 行以**行内策略**重捕获 (决策 2
无短路, 决策 8 行级策略回源);行级失败聚合 reason_code 返回 200 (决策 3
best-effort)。整体失败为 400:policy 联合校验不一致 → ``invalid_policy``
(``BulkConfigInvalidPolicyError``);items 去重键重复 / 定位字段不命中当前
eligibility 行 → ``invalid_param`` (``BulkItemsDuplicateError`` /
``BulkItemNotEligibleError``)。v1 的 404 ``bulk_config_missing`` / 400
``bulk_disabled`` 已随 items 驱动下线, 不再读 app 级配置。HTTP 异常类从
``login_binding_bulk_config`` import 单一定义 (类名 snake_case == wire code);
Pydantic ``extra="forbid"`` + 形状/范围错误走 ``handle_value_error`` →
400 ``invalid_param``;cookies 从 ``request.cookies`` 全量透传, 仅驻请求栈
不进日志。
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from werkzeug.exceptions import NotFound

from controllers.common.schema import register_schema_models
from controllers.console import console_ns
from controllers.console.app.login_binding_bulk_config import InvalidParam, InvalidPolicy
from controllers.console.app.wraps import get_app_model
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    rbac_permission_required,
    setup_required,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from extensions.ext_database import db
from libs.login import current_account_with_tenant, login_required
from models.account import Account
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    UserExpiresPolicy,
)
from services.offline_login_binding.bulk_config_service import BulkConfigInvalidPolicyError
from services.offline_login_binding.service import (
    BindingConflictError,
    BulkAuthorizeItem,
    BulkAuthorizeResult,
    BulkItemNotEligibleError,
    BulkItemsDuplicateError,
    DeclarationNotFoundError,
    MissingCookieError,
    OfflineLoginBindingError,
    OfflineLoginBindingService,
    PreviewNotFoundError,
)

logger = logging.getLogger(__name__)

_SCOPE = OfflineLoginBindingScope.SERVICE_API


# ─────── Pydantic schema(契约 §4.2,命名与 trigger 面板平行)───────


class OfflineLoginBindingCreatePayload(BaseModel):
    """POST 创建。``declaration_type`` 决定走 forward / exchange 双轨(决策 5.5)。"""

    model_config = ConfigDict(extra="forbid")

    registered_domain: str = Field(..., description="工具 servers[0].url 的注册域")
    tool_id: str = Field(..., description="目标 API 工具(ApiToolProvider) id")
    declaration_type: Literal["forward", "exchange"] = Field(..., description="声明类型(forward / exchange)")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(
        ..., description="用户配置的过期策略 (三层 min 之一)"
    )
    custom_days: int | None = Field(default=None, description="CUSTOM_DAYS 模式必填, 其他模式必须 None")


class OfflineLoginBindingRecapturePayload(BaseModel):
    """POST recapture (契约 §4.4): 按原 ``capture_source`` 重捕获。"""

    model_config = ConfigDict(extra="forbid")

    user_expires_policy: Literal["follow_cookie", "custom_days"] | None = Field(default=None)
    custom_days: int | None = Field(default=None)


class OfflineLoginBindingPreviewPayload(BaseModel):
    """POST preview (两步授权第 1 步, 契约 §4.4): 立即产生 capture, Redis 短 TTL 暂存,
    前端拿到 ``preview_token`` 用以 confirm (决策 4 UX 透明化)。"""

    model_config = ConfigDict(extra="forbid")

    tool_id: str = Field(..., description="目标 API 工具(ApiToolProvider) id")
    declaration_type: Literal["forward", "exchange"] = Field(...)
    registered_domain: str = Field(..., description="工具 servers[0].url 的注册域")


class OfflineLoginBindingConfirmPayload(BaseModel):
    """POST confirm (两步授权第 2 步, 契约 §4.4): 凭 ``preview_token`` 一次性消费,
    落 PG 并返回 binding (含 ``actual_cookie_ttl_seconds`` / ``was_capped``)。"""

    model_config = ConfigDict(extra="forbid")

    preview_token: str = Field(..., description="preview endpoint 返回的一次性 token")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(...)
    custom_days: int | None = Field(default=None)


class OfflineLoginBindingRecaptureConfirmPayload(BaseModel):
    """POST recapture-confirm (两步重授权第 2 步): ``preview_token`` 一次性消费,
    UPDATE 同一行 binding, 返回最新 binding。"""

    model_config = ConfigDict(extra="forbid")

    preview_token: str = Field(..., description="recapture-preview endpoint 返回的一次性 token")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(...)
    custom_days: int | None = Field(default=None)


register_schema_models(
    console_ns,
    OfflineLoginBindingCreatePayload,
    OfflineLoginBindingRecapturePayload,
    OfflineLoginBindingPreviewPayload,
    OfflineLoginBindingConfirmPayload,
    OfflineLoginBindingRecaptureConfirmPayload,
)


# ─────── 序列化(service_api scope 专属形态)───────


def _compute_was_capped(binding: OfflineLoginBinding) -> bool:
    """与 trigger 面板同名逻辑 (决策 4 UX 透明化): ``effective < user_requested``。"""
    policy = binding.user_expires_policy
    if policy == UserExpiresPolicy.FOLLOW_COOKIE:
        return False
    if binding.created_at is None:
        return False
    created_at_epoch = int(binding.created_at.timestamp())
    if policy == UserExpiresPolicy.CUSTOM_DAYS:
        if not binding.custom_days or binding.custom_days <= 0:
            return False
        user_requested = created_at_epoch + binding.custom_days * 86400
        return int(binding.effective_expires_at) < user_requested
    return False


def _serialize_binding(binding: OfflineLoginBinding) -> dict[str, Any]:
    """序列化 binding — service_api 形态带 ``scope_type``/``scope_id``, **无** ``trigger_id``。

    **绝不**回传 ``wrapped_capture`` 或任何明文。
    """
    created_at_epoch = int(binding.created_at.timestamp()) if binding.created_at else None
    actual_cookie_ttl_seconds = (
        max(0, int(binding.item_expires_at) - created_at_epoch) if created_at_epoch is not None else None
    )
    return {
        "id": binding.id,
        "tenant_id": binding.tenant_id,
        "app_id": binding.app_id,
        "scope_type": binding.scope_type.value,
        "scope_id": binding.scope_id,
        "account_id": binding.account_id,
        "registered_domain": binding.registered_domain,
        "capture_source": binding.capture_source.value,
        "user_expires_policy": binding.user_expires_policy.value,
        "custom_days": binding.custom_days,
        "status": binding.status.value,
        "revoked_reason": binding.revoked_reason.value if binding.revoked_reason else None,
        "revoked_at": int(binding.revoked_at.timestamp()) if binding.revoked_at else None,
        "revoked_by": binding.revoked_by,
        "item_expires_at": int(binding.item_expires_at),
        "effective_expires_at": int(binding.effective_expires_at),
        "actual_cookie_ttl_seconds": actual_cookie_ttl_seconds,
        "was_capped": _compute_was_capped(binding),
        "last_used_at": int(binding.last_used_at.timestamp()) if binding.last_used_at else None,
        "created_at": created_at_epoch,
        "updated_at": int(binding.updated_at.timestamp()) if binding.updated_at else None,
    }


def _serialize_eligibility(row) -> dict[str, Any]:
    return {
        "tool_id": row.tool_id,
        "tool_title": row.tool_title,
        "tool_index": row.tool_index,
        "registered_domain": row.registered_domain,
        "declaration_type": row.declaration_type,
        "cookie_name": row.cookie_name,
        "cookie_natural_ttl_seconds": row.cookie_natural_ttl_seconds,
        "cookie_natural_expires_at": row.cookie_natural_expires_at,
        "current_binding": _serialize_binding(row.current_binding) if row.current_binding is not None else None,
        "current_binding_status_view": row.current_binding_status_view,
    }


# ─────── 资源加载辅助(scope 意识)───────


def _load_binding_or_404(session: Session, *, tenant_id: str, app: App, binding_id: str) -> OfflineLoginBinding:
    """定位 binding 并断言归属: tenant + app + scope_type='service_api' + scope_id=app.id。

    任一不符 → 404 资源隐藏 (不暴露存在性)。
    """
    binding = OfflineLoginBindingService.get_binding(tenant_id=tenant_id, binding_id=binding_id, session=session)
    if binding is None or binding.app_id != app.id or binding.scope_type != _SCOPE or binding.scope_id != app.id:
        raise NotFound("binding not found")
    return binding


# ─────── 异常翻译(与 trigger 面板一致)───────


def _translate_error(exc: OfflineLoginBindingError) -> tuple[dict[str, Any], int]:
    if isinstance(exc, BindingConflictError):
        return {"error": "already_exists"}, 409
    if isinstance(exc, DeclarationNotFoundError):
        return {"error": "invalid_input"}, 400
    if isinstance(exc, MissingCookieError):
        return {"error": "missing_cookie", "cookie_name": exc.cookie_name}, 400
    if isinstance(exc, PreviewNotFoundError):
        return {"error": "invalid_input", "code": "preview_expired"}, 400
    return {"error": "internal"}, 500


def _current_account_and_tenant() -> tuple[Account, str]:
    account, tenant_id = current_account_with_tenant()
    return account, str(tenant_id)


def _request_cookies_dict() -> dict[str, str]:
    return {str(k): str(v) for k, v in (request.cookies or {}).items()}


def _request_headers_dict() -> dict[str, str]:
    """提取原始请求 header(去除 Host / Content-Length / Connection 等无效的回放键)。
    exchange 类型 declaration.user_token_in == "header" 时,真实 sso ticket 来自这里。"""
    return {
        str(k): str(v)
        for k, v in (request.headers or {}).items()
        if str(k).lower() not in {"host", "content-length", "connection", "transfer-encoding"}
    }


# ─────── Endpoints ───────


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/eligibility")
class OfflineLoginBindingEligibilityApi(Resource):
    @console_ns.doc("list_offline_login_binding_eligibility")
    @console_ns.doc(description="List login-binding eligibility rows for Service API scope (PUBLISHED role)")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App):
        _, tenant_id = _current_account_and_tenant()
        with Session(db.engine, expire_on_commit=False) as session:
            rows = OfflineLoginBindingService.list_eligibility(
                tenant_id=tenant_id,
                app=app_model,
                scope_type=_SCOPE,
                scope_id=app_model.id,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
                request_cookies=_request_cookies_dict(),
            )
        return {"data": [_serialize_eligibility(r) for r in rows], "total": len(rows)}, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings")
class OfflineLoginBindingListCreateApi(Resource):
    @console_ns.doc("list_offline_login_bindings")
    @console_ns.doc(description="List bindings of Service API scope")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App):
        _, tenant_id = _current_account_and_tenant()
        with Session(db.engine, expire_on_commit=False) as session:
            bindings = OfflineLoginBindingService.list_bindings_by_scope(
                tenant_id=tenant_id, app=app_model, scope_type=_SCOPE, scope_id=app_model.id, session=session
            )
        return {"data": [_serialize_binding(b) for b in bindings]}, 200

    @console_ns.doc("create_offline_login_binding")
    @console_ns.doc(description="Capture a new Service API login binding (forward | exchange)")
    @console_ns.expect(console_ns.models[OfflineLoginBindingCreatePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App):
        payload = OfflineLoginBindingCreatePayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()

        session = Session(db.engine, expire_on_commit=False)
        try:
            declaration = OfflineLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                tool_id=payload.tool_id,
                declaration_type=payload.declaration_type,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(
                    f"no x-login-{payload.declaration_type} declaration for tool_id={payload.tool_id}"
                )
            user_policy = UserExpiresPolicy(payload.user_expires_policy)
            if payload.declaration_type == "forward":
                binding = OfflineLoginBindingService.capture_forward(
                    tenant_id=tenant_id,
                    app=app_model,
                    scope_type=_SCOPE,
                    scope_id=app_model.id,
                    account=account,
                    declaration=declaration,
                    registered_domain_value=payload.registered_domain,
                    request_cookies=_request_cookies_dict(),
                    user_expires_policy=user_policy,
                    custom_days=payload.custom_days,
                    session=session,
                )
            else:
                exchange_url = OfflineLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    tool_id=payload.tool_id,
                    runtime_role=RuntimeRole.PUBLISHED,
                    session=session,
                )
                binding = OfflineLoginBindingService.capture_exchange(
                    tenant_id=tenant_id,
                    app=app_model,
                    scope_type=_SCOPE,
                    scope_id=app_model.id,
                    account=account,
                    declaration=declaration,
                    registered_domain_value=payload.registered_domain,
                    exchange_url=exchange_url,
                    exchange_method="post",
                    request_cookies=_request_cookies_dict(),
                    user_expires_policy=user_policy,
                    custom_days=payload.custom_days,
                    session=session,
                )
            session.commit()
            # 序列化必须在 session.close() 之前
            result = _serialize_binding(binding)
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/preview")
class OfflineLoginBindingPreviewApi(Resource):
    @console_ns.doc("preview_offline_login_binding")
    @console_ns.doc(description="Two-step authorize step 1: capture → Redis short TTL, returns preview_token")
    @console_ns.expect(console_ns.models[OfflineLoginBindingPreviewPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App):
        payload = OfflineLoginBindingPreviewPayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            result = OfflineLoginBindingService.preview_capture(
                tenant_id=tenant_id,
                app=app_model,
                scope_type=_SCOPE,
                scope_id=app_model.id,
                runtime_role=RuntimeRole.PUBLISHED,
                account=account,
                tool_id=payload.tool_id,
                declaration_type=payload.declaration_type,
                registered_domain_value=payload.registered_domain,
                request_cookies=_request_cookies_dict(),
                request_headers=_request_headers_dict(),
                session=session,
            )
            # preview 不写 PG, 仅查 schema + 写 Redis; 不需要 commit
            session.rollback()
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return {
            "preview_token": result["preview_token"],
            "capture_source": result["capture_source"],
            "registered_domain": result["registered_domain"],
            "cookie_natural_ttl_seconds": result.get("cookie_natural_ttl_seconds"),
            "cookie_natural_expires_at": result.get("cookie_natural_expires_at"),
            "cookie_is_session": result.get("cookie_is_session", False),
            "items_summary": result.get("items_summary") or [],
        }, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/confirm")
class OfflineLoginBindingConfirmApi(Resource):
    @console_ns.doc("confirm_offline_login_binding")
    @console_ns.doc(description="Two-step authorize step 2: consume preview_token → persist binding to PG")
    @console_ns.expect(console_ns.models[OfflineLoginBindingConfirmPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App):
        payload = OfflineLoginBindingConfirmPayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = OfflineLoginBindingService.confirm_capture(
                tenant_id=tenant_id,
                app=app_model,
                account=account,
                preview_token=payload.preview_token,
                user_expires_policy=UserExpiresPolicy(payload.user_expires_policy),
                custom_days=payload.custom_days,
                session=session,
            )
            session.commit()
            # 序列化必须在 session.close() 之前, 避免 server_default 字段
            # (created_at / updated_at) 在 commit 后被 expire 触发 detached lazy refresh
            result = _serialize_binding(binding)
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/<uuid:binding_id>")
class OfflineLoginBindingDetailApi(Resource):
    @console_ns.doc("get_offline_login_binding")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App, binding_id: str):
        _, tenant_id = _current_account_and_tenant()
        with Session(db.engine, expire_on_commit=False) as session:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            return _serialize_binding(binding), 200

    @console_ns.doc("delete_offline_login_binding")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_MANAGE)
    @get_app_model
    def delete(self, app_model: App, binding_id: str):
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            OfflineLoginBindingService.delete_binding(tenant_id=tenant_id, binding=binding, session=session)
            session.commit()
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return {"result": "ok"}, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/<uuid:binding_id>/revoke")
class OfflineLoginBindingRevokeApi(Resource):
    @console_ns.doc("revoke_offline_login_binding")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_MANAGE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        account, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            updated = OfflineLoginBindingService.revoke(
                tenant_id=tenant_id,
                binding=binding,
                current_user_id=account.id,
                session=session,
            )
            session.commit()
            # server_default/onupdate 列在 commit 后处于 expired 状态,
            # 序列化必须在 session.close() 前完成,否则 DetachedInstanceError。
            result = _serialize_binding(updated)
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/<uuid:binding_id>/recapture")
class OfflineLoginBindingRecaptureApi(Resource):
    @console_ns.doc("recapture_offline_login_binding")
    @console_ns.expect(console_ns.models[OfflineLoginBindingRecapturePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        payload = OfflineLoginBindingRecapturePayload.model_validate(console_ns.payload or {})
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            tool_id = OfflineLoginBindingService.find_tool_id_by_domain(
                tenant_id=tenant_id,
                app=app_model,
                registered_domain_value=binding.registered_domain,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
            )
            if not tool_id:
                raise DeclarationNotFoundError(
                    f"no declaration available for binding.registered_domain={binding.registered_domain}"
                )
            declaration_type: Literal["forward", "exchange"] = (
                "forward" if binding.capture_source == CaptureSource.FORWARD else "exchange"
            )
            declaration = OfflineLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                tool_id=tool_id,
                declaration_type=declaration_type,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(f"no x-login-{declaration_type} declaration for tool_id={tool_id}")
            user_policy = (
                UserExpiresPolicy(payload.user_expires_policy) if payload.user_expires_policy is not None else None
            )
            # exchange 类型也需要从浏览器 cookie 提取 user_token(sso ticket)发起交换;
            # forward 则需要 cookies 提取声明 cookie 值。两类都要 cookies,统一注入。
            request_cookies = _request_cookies_dict()
            exchange_url = ""
            if declaration_type == "exchange":
                exchange_url = OfflineLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    tool_id=tool_id,
                    runtime_role=RuntimeRole.PUBLISHED,
                    session=session,
                )
            updated = OfflineLoginBindingService.recapture(
                tenant_id=tenant_id,
                binding=binding,
                declaration=declaration,
                request_cookies=request_cookies,
                user_expires_policy=user_policy,
                custom_days=payload.custom_days,
                exchange_url=exchange_url,
                exchange_method="post",
                session=session,
            )
            session.commit()
            # 同 revoke:commit 后 server_default/onupdate 列 expired,
            # 序列化必须在 close 前完成。
            result = _serialize_binding(updated)
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/<uuid:binding_id>/recapture-preview")
class OfflineLoginBindingRecapturePreviewApi(Resource):
    @console_ns.doc("preview_recapture_offline_login_binding")
    @console_ns.doc(
        description="Two-step re-authorize step 1: probe (forward cookies / exchange) without writing PG; "
        "stash capture in Redis 5 min under preview_token, so dialog can show real natural TTL before commit"
    )
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            tool_id = OfflineLoginBindingService.find_tool_id_by_domain(
                tenant_id=tenant_id,
                app=app_model,
                registered_domain_value=binding.registered_domain,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
            )
            if not tool_id:
                raise DeclarationNotFoundError(
                    f"no declaration available for binding.registered_domain={binding.registered_domain}"
                )
            declaration_type: Literal["forward", "exchange"] = (
                "forward" if binding.capture_source == CaptureSource.FORWARD else "exchange"
            )
            declaration = OfflineLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                tool_id=tool_id,
                declaration_type=declaration_type,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(f"no x-login-{declaration_type} declaration for tool_id={tool_id}")
            exchange_url = ""
            if declaration_type == "exchange":
                exchange_url = OfflineLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    tool_id=tool_id,
                    runtime_role=RuntimeRole.PUBLISHED,
                    session=session,
                )
            result = OfflineLoginBindingService.preview_recapture(
                tenant_id=tenant_id,
                binding=binding,
                declaration=declaration,
                request_cookies=_request_cookies_dict(),
                request_headers=_request_headers_dict(),
                exchange_url=exchange_url,
                exchange_method="post",
                session=session,
            )
            # preview 不写 PG; rollback 清掉 schema load 的隐式 transaction
            session.rollback()
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return {
            "preview_token": result["preview_token"],
            "capture_source": result["capture_source"],
            "registered_domain": result["registered_domain"],
            "binding_id": result["binding_id"],
            "cookie_natural_ttl_seconds": result.get("cookie_natural_ttl_seconds"),
            "cookie_natural_expires_at": result.get("cookie_natural_expires_at"),
            "cookie_is_session": result.get("cookie_is_session", False),
            "items_summary": result.get("items_summary") or [],
        }, 200


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/<uuid:binding_id>/recapture-confirm")
class OfflineLoginBindingRecaptureConfirmApi(Resource):
    @console_ns.doc("confirm_recapture_offline_login_binding")
    @console_ns.doc(
        description="Two-step re-authorize step 2: consume preview_token → UPDATE the same binding row "
        "(binding_id unchanged, revoked_* cleared, item/effective refreshed)"
    )
    @console_ns.expect(console_ns.models[OfflineLoginBindingRecaptureConfirmPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        payload = OfflineLoginBindingRecaptureConfirmPayload.model_validate(console_ns.payload or {})
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            updated = OfflineLoginBindingService.confirm_recapture(
                tenant_id=tenant_id,
                binding=binding,
                preview_token=payload.preview_token,
                user_expires_policy=UserExpiresPolicy(payload.user_expires_policy),
                custom_days=payload.custom_days,
                session=session,
            )
            session.commit()
            # 与其它写路径相同: commit 后 updated_at/created_at 处于 expired 状态,
            # 必须先序列化再 close, 否则 DetachedInstanceError。
            result = _serialize_binding(updated)
        except OfflineLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


# ─────── App 级选择式一键授权 (app-bulk-login-binding v2, TRD §9 / 契约 §12.2) ───────


class OfflineLoginBindingBulkAuthorizeItemPayload(BaseModel):
    """bulk-authorize 单行请求项 (契约 §12.2)。

    形状/范围由 Pydantic 负责 (→ 400 ``invalid_param``);``policy × custom_days``
    联合校验刻意**不**下沉到 Pydantic — 契约要求不一致时返回 400
    ``invalid_policy`` (service 层 ``BulkConfigInvalidPolicyError``),
    而非 ``handle_value_error`` 默认的 ``invalid_param``。
    """

    model_config = ConfigDict(extra="forbid")

    scope_type: Literal["service_api", "trigger"] = Field(..., description="行 scope (无 'app'; 决策 1)")
    scope_id: str = Field(..., min_length=1, description="service_api 恒等于 app_id; trigger 为 trigger_id")
    tool_id: str = Field(..., min_length=1, description="目标 API 工具 (ApiToolProvider) id")
    registered_domain: str = Field(..., min_length=1, description="工具 servers[0].url 的注册域")
    declaration_type: Literal["forward", "exchange"] = Field(...)
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(
        ..., description="行级过期策略 (行级回源, 决策 8)"
    )
    custom_days: int | None = Field(default=None, ge=1, le=90)


class OfflineLoginBindingBulkAuthorizePayload(BaseModel):
    """``items`` 必填, 可为空列表 (→ 200 ``total_rows=0``, 不执行任何捕获)。"""

    model_config = ConfigDict(extra="forbid")

    items: list[OfflineLoginBindingBulkAuthorizeItemPayload] = Field(..., description="行级授权项")


register_schema_models(console_ns, OfflineLoginBindingBulkAuthorizePayload, OfflineLoginBindingBulkAuthorizeItemPayload)


def _to_bulk_items(payload: OfflineLoginBindingBulkAuthorizePayload) -> list[BulkAuthorizeItem]:
    return [
        BulkAuthorizeItem(
            scope_type=OfflineLoginBindingScope(item.scope_type),
            scope_id=item.scope_id,
            tool_id=item.tool_id,
            registered_domain=item.registered_domain,
            declaration_type=item.declaration_type,
            user_expires_policy=UserExpiresPolicy(item.user_expires_policy),
            custom_days=item.custom_days,
        )
        for item in payload.items
    ]


def _serialize_bulk_result(result: BulkAuthorizeResult) -> dict[str, Any]:
    """bulk_authorize 聚合结果 → 契约 §4.2 响应。

    ``scope_type`` 序列化为枚举字面量;``effective_expires_at`` 为 epoch int
    (与单行 binding 实体一致, 非配置实体的 ISO8601 形态)。
    """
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


@console_ns.route("/apps/<uuid:app_id>/offline-login-bindings/bulk-authorize")
class OfflineLoginBindingBulkAuthorizeApi(Resource):
    @console_ns.doc("bulk_authorize_offline_login_bindings")
    @console_ns.doc(
        description="Re-capture login bindings for the SELECTED (scope, domain, tool) rows "
        "with each item's own expiry policy; per-row failures are aggregated, "
        "whole-call failures are 400 invalid_policy / invalid_param only"
    )
    @console_ns.expect(console_ns.models[OfflineLoginBindingBulkAuthorizePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App):
        payload = OfflineLoginBindingBulkAuthorizePayload.model_validate(console_ns.payload or {})
        account, tenant_id = _current_account_and_tenant()
        cookies = _request_cookies_dict()

        session = Session(db.engine, expire_on_commit=False)
        try:
            result = OfflineLoginBindingService.bulk_authorize(
                app=app_model,
                tenant_id=tenant_id,
                account=account,
                cookies=cookies,
                items=_to_bulk_items(payload),
                session=session,
            )
            session.commit()
        except BulkConfigInvalidPolicyError as exc:
            session.rollback()
            raise InvalidPolicy(str(exc)) from exc
        except (BulkItemsDuplicateError, BulkItemNotEligibleError) as exc:
            session.rollback()
            raise InvalidParam(str(exc)) from exc
        finally:
            session.close()

        return _serialize_bulk_result(result), 200

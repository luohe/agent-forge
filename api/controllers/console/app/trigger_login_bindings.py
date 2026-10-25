"""Console endpoints for trigger login bindings (触发器登录态绑定).

Exposes the management surface the new trigger login-binding UI consumes:
eligibility listing, capture (forward / exchange dual), read / patch / revoke /
delete, and recapture. All routes are thin adapters over
``TriggerLoginBindingService``. Sessions are committed at the controller
boundary; services are flush-only (后端 TRD §5)。

错误协议（契约 §4.3）:
- ``BindingConflictError`` → 409 ``{"error": "already_exists"}``
- ``DeclarationNotFoundError`` → 400 ``{"error": "invalid_input"}``
- ``MissingCookieError`` → 400 ``{"error": "missing_cookie", "cookie_name": ...}``
- 其他 ``TriggerLoginBindingError`` → 500 ``{"error": "internal"}``
- 资源不存在或跨 tenant/app → 404 (资源隐藏,不暴露存在性)

**Payload 边界(决策 5.5)**: 创建/更新模型 ``extra="forbid"``, 绝不允许
``user_credentials`` 字段。``user_token`` 始终由 controller 注入空串 —
本期不接受任何明文凭证(决策 5.5 + 决策 8)。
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
from controllers.console.app.wraps import get_app_model
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    rbac_permission_required,
    setup_required,
)
from extensions.ext_database import db
from libs.login import current_account_with_tenant, login_required
from models.account import Account
from models.model import App
from models.trigger import AppTrigger
from models.trigger_login_binding import (
    CaptureSource,
    TriggerLoginBinding,
    UserExpiresPolicy,
)
from services.trigger.app_trigger_service import AppTriggerService
from services.trigger.trigger_login_binding_service import (
    BindingConflictError,
    DeclarationNotFoundError,
    MissingCookieError,
    PreviewNotFoundError,
    TriggerLoginBindingError,
    TriggerLoginBindingService,
)

logger = logging.getLogger(__name__)


# ─────── Pydantic schema(契约 §4.2)───────


class TriggerLoginBindingCreatePayload(BaseModel):
    """POST 创建。``declaration_type`` 决定走 forward / exchange 双轨(决策 5.5)。"""

    model_config = ConfigDict(extra="forbid")

    registered_domain: str = Field(..., description="工具 servers[0].url 的注册域")
    tool_id: str = Field(..., description="目标 API 工具(ApiToolProvider) id")
    declaration_type: Literal["forward", "exchange"] = Field(..., description="声明类型(forward / exchange)")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(
        ..., description="用户配置的过期策略 (三层 min 之一)"
    )
    custom_days: int | None = Field(default=None, description="CUSTOM_DAYS 模式必填, 其他模式必须 None")


class TriggerLoginBindingUpdatePayload(BaseModel):
    """PATCH 调整过期策略 (契约 §4.5)。"""

    model_config = ConfigDict(extra="forbid")

    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(...)
    custom_days: int | None = Field(default=None)


class TriggerLoginBindingRecapturePayload(BaseModel):
    """POST recapture (契约 §4.4): 按原 ``capture_source`` 重捕获。"""

    model_config = ConfigDict(extra="forbid")

    user_expires_policy: Literal["follow_cookie", "custom_days"] | None = Field(default=None)
    custom_days: int | None = Field(default=None)


class TriggerLoginBindingPreviewPayload(BaseModel):
    """POST preview (两步授权第 1 步, 契约 §4.4): 立即产生 capture, Redis 短 TTL 暂存,
    前端拿到 ``preview_token`` 用以 confirm (决策 4 UX 透明化 — 用户能看到 cookie 自然寿命)。"""

    model_config = ConfigDict(extra="forbid")

    tool_id: str = Field(..., description="目标 API 工具(ApiToolProvider) id")
    declaration_type: Literal["forward", "exchange"] = Field(...)
    registered_domain: str = Field(..., description="工具 servers[0].url 的注册域")


class TriggerLoginBindingConfirmPayload(BaseModel):
    """POST confirm (两步授权第 2 步, 契约 §4.4): 凭 ``preview_token`` 一次性消费,
    落 PG 并返回 binding (含 ``actual_cookie_ttl_seconds`` / ``was_capped``)。"""

    model_config = ConfigDict(extra="forbid")

    preview_token: str = Field(..., description="preview endpoint 返回的一次性 token")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(...)
    custom_days: int | None = Field(default=None)


class TriggerLoginBindingRecaptureConfirmPayload(BaseModel):
    """POST recapture-confirm (两步重授权第 2 步): ``preview_token`` 一次性消费,
    UPDATE 同一行 binding, 返回最新 binding。"""

    model_config = ConfigDict(extra="forbid")

    preview_token: str = Field(..., description="recapture-preview endpoint 返回的一次性 token")
    user_expires_policy: Literal["follow_cookie", "custom_days"] = Field(...)
    custom_days: int | None = Field(default=None)


register_schema_models(
    console_ns,
    TriggerLoginBindingCreatePayload,
    TriggerLoginBindingUpdatePayload,
    TriggerLoginBindingRecapturePayload,
    TriggerLoginBindingPreviewPayload,
    TriggerLoginBindingConfirmPayload,
    TriggerLoginBindingRecaptureConfirmPayload,
)


# ─────── 序列化 ───────


def _compute_was_capped(binding: TriggerLoginBinding) -> bool:
    """判断用户配置的过期策略是否被三层 min 压到 (决策 4 UX 透明化)。

    推回 user_requested_expires_at:
    - follow_cookie → 等于 item_expires_at, 不会被自身压 (用户没主动收口)。
    - custom_days   → ``created_at + custom_days * 86400``。

    ``was_capped = effective < user_requested``, 也即"用户本来想要的过期时间
    被 item / TTL_CAP 其中一方压小"。follow_cookie 的用户期望 = item 自然寿命,
    按定义不会 capped。

    注: P5 起 ``max_cap`` policy 已下线(与 follow_cookie 数学等价), 故不再处理。
    """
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


def _serialize_binding(binding: TriggerLoginBinding) -> dict[str, Any]:
    """序列化 binding 至契约 §4.2 响应。**绝不**回传 ``wrapped_capture`` 或任何明文。"""
    created_at_epoch = int(binding.created_at.timestamp()) if binding.created_at else None
    actual_cookie_ttl_seconds = (
        max(0, int(binding.item_expires_at) - created_at_epoch) if created_at_epoch is not None else None
    )
    return {
        "id": binding.id,
        "tenant_id": binding.tenant_id,
        "app_id": binding.app_id,
        "trigger_id": binding.trigger_id,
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


# ─────── 资源加载辅助 ───────


def _load_trigger_or_404(tenant_id: str, trigger_id: str, app: App) -> AppTrigger:
    trigger = AppTriggerService.get_trigger(tenant_id, trigger_id)
    if trigger is None or trigger.app_id != app.id:
        raise NotFound("trigger not found")
    return trigger


def _load_binding_or_404(
    session: Session, *, tenant_id: str, app: App, binding_id: str
) -> TriggerLoginBinding:
    binding = TriggerLoginBindingService.get_binding(tenant_id=tenant_id, binding_id=binding_id, session=session)
    if binding is None or binding.app_id != app.id:
        # 资源隐藏: 跨 tenant 或跨 app 都视为 404 (不暴露存在性)
        raise NotFound("binding not found")
    return binding


# ─────── 异常翻译 ───────


def _translate_error(exc: TriggerLoginBindingError) -> tuple[dict[str, Any], int]:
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


@console_ns.route("/apps/<uuid:app_id>/triggers/<uuid:trigger_id>/login-binding-eligibility")
class TriggerLoginBindingEligibilityApi(Resource):
    @console_ns.doc("list_trigger_login_binding_eligibility")
    @console_ns.doc(description="List login-binding eligibility rows for one trigger")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App, trigger_id: str):
        _, tenant_id = _current_account_and_tenant()
        trigger = _load_trigger_or_404(tenant_id, str(trigger_id), app_model)
        with Session(db.engine, expire_on_commit=False) as session:
            rows = TriggerLoginBindingService.list_eligibility(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                session=session,
                request_cookies=_request_cookies_dict(),
            )
        return {"data": [_serialize_eligibility(r) for r in rows], "total": len(rows)}, 200


@console_ns.route("/apps/<uuid:app_id>/triggers/<uuid:trigger_id>/login-bindings")
class TriggerLoginBindingListCreateApi(Resource):
    @console_ns.doc("list_trigger_login_bindings")
    @console_ns.doc(description="List bindings owned by one trigger")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App, trigger_id: str):
        _, tenant_id = _current_account_and_tenant()
        trigger = _load_trigger_or_404(tenant_id, str(trigger_id), app_model)
        with Session(db.engine, expire_on_commit=False) as session:
            bindings = TriggerLoginBindingService.list_bindings_by_trigger(
                tenant_id=tenant_id, app=app_model, trigger=trigger, session=session
            )
        return {"data": [_serialize_binding(b) for b in bindings]}, 200

    @console_ns.doc("create_trigger_login_binding")
    @console_ns.doc(description="Capture a new login binding (forward | exchange)")
    @console_ns.expect(console_ns.models[TriggerLoginBindingCreatePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, trigger_id: str):
        payload = TriggerLoginBindingCreatePayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()
        trigger = _load_trigger_or_404(tenant_id, str(trigger_id), app_model)

        session = Session(db.engine, expire_on_commit=False)
        try:
            declaration = TriggerLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                tool_id=payload.tool_id,
                declaration_type=payload.declaration_type,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(
                    f"no x-login-{payload.declaration_type} declaration for tool_id={payload.tool_id}"
                )
            user_policy = UserExpiresPolicy(payload.user_expires_policy)
            if payload.declaration_type == "forward":
                binding = TriggerLoginBindingService.capture_forward(
                    tenant_id=tenant_id,
                    app=app_model,
                    trigger=trigger,
                    account=account,
                    declaration=declaration,
                    registered_domain_value=payload.registered_domain,
                    request_cookies=_request_cookies_dict(),
                    user_expires_policy=user_policy,
                    custom_days=payload.custom_days,
                    session=session,
                )
            else:
                exchange_url = TriggerLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    trigger=trigger,
                    tool_id=payload.tool_id,
                    session=session,
                )
                binding = TriggerLoginBindingService.capture_exchange(
                    tenant_id=tenant_id,
                    app=app_model,
                    trigger=trigger,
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
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/triggers/<uuid:trigger_id>/login-bindings/preview")
class TriggerLoginBindingPreviewApi(Resource):
    @console_ns.doc("preview_trigger_login_binding")
    @console_ns.doc(description="Two-step authorize step 1: capture → Redis short TTL, returns preview_token")
    @console_ns.expect(console_ns.models[TriggerLoginBindingPreviewPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, trigger_id: str):
        payload = TriggerLoginBindingPreviewPayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()
        trigger = _load_trigger_or_404(tenant_id, str(trigger_id), app_model)
        session = Session(db.engine, expire_on_commit=False)
        try:
            result = TriggerLoginBindingService.preview_capture(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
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
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        # 决策 4 P5 修订: exchange 全 session cookie 时显式带 cookie_is_session=True,
        # 前端据此禁用 follow_cookie 选项。缺省 False 兼容旧逻辑。
        return {
            "preview_token": result["preview_token"],
            "capture_source": result["capture_source"],
            "registered_domain": result["registered_domain"],
            "cookie_natural_ttl_seconds": result.get("cookie_natural_ttl_seconds"),
            "cookie_natural_expires_at": result.get("cookie_natural_expires_at"),
            "cookie_is_session": result.get("cookie_is_session", False),
            "items_summary": result.get("items_summary") or [],
        }, 200


@console_ns.route("/apps/<uuid:app_id>/triggers/<uuid:trigger_id>/login-bindings/confirm")
class TriggerLoginBindingConfirmApi(Resource):
    @console_ns.doc("confirm_trigger_login_binding")
    @console_ns.doc(description="Two-step authorize step 2: consume preview_token → persist binding to PG")
    @console_ns.expect(console_ns.models[TriggerLoginBindingConfirmPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, trigger_id: str):
        payload = TriggerLoginBindingConfirmPayload.model_validate(console_ns.payload)
        account, tenant_id = _current_account_and_tenant()
        # 触发器还是要走一次 _load_trigger_or_404 以便把 trigger 存在性 + app scope 检查提前
        trigger = _load_trigger_or_404(tenant_id, str(trigger_id), app_model)
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = TriggerLoginBindingService.confirm_capture(
                tenant_id=tenant_id,
                app=app_model,
                account=account,
                preview_token=payload.preview_token,
                user_expires_policy=UserExpiresPolicy(payload.user_expires_policy),
                custom_days=payload.custom_days,
                session=session,
            )
            if binding.trigger_id != str(trigger.id):
                # preview_token 触发 trigger 校验失败, 资源隐藏
                session.rollback()
                raise PreviewNotFoundError("preview_token trigger mismatch")
            session.commit()
            # 序列化必须在 session.close() 之前, 避免 server_default 字段
            # (created_at / updated_at) 在 commit 后被 expire 触发 detached lazy refresh
            result = _serialize_binding(binding)
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/trigger-login-bindings/<uuid:binding_id>")
class TriggerLoginBindingDetailApi(Resource):
    @console_ns.doc("get_trigger_login_binding")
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

    @console_ns.doc("patch_trigger_login_binding")
    @console_ns.expect(console_ns.models[TriggerLoginBindingUpdatePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def patch(self, app_model: App, binding_id: str):
        payload = TriggerLoginBindingUpdatePayload.model_validate(console_ns.payload)
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            updated = TriggerLoginBindingService.patch_expiry(
                tenant_id=tenant_id,
                binding=binding,
                user_expires_policy=UserExpiresPolicy(payload.user_expires_policy),
                custom_days=payload.custom_days,
                session=session,
            )
            session.commit()
            # 序列化必须在 session.close() 之前:
            # updated_at 列声明 server_default + onupdate, commit 后 SQLAlchemy 会标 expired
            # 待 refresh (即便 expire_on_commit=False); close 后再访问 detached instance 的
            # expired 字段会抛 DetachedInstanceError。
            result = _serialize_binding(updated)
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200

    @console_ns.doc("delete_trigger_login_binding")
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
            TriggerLoginBindingService.delete_binding(tenant_id=tenant_id, binding=binding, session=session)
            session.commit()
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return {"result": "ok"}, 200


@console_ns.route("/apps/<uuid:app_id>/trigger-login-bindings/<uuid:binding_id>/revoke")
class TriggerLoginBindingRevokeApi(Resource):
    @console_ns.doc("revoke_trigger_login_binding")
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
            updated = TriggerLoginBindingService.revoke(
                tenant_id=tenant_id,
                binding=binding,
                current_user_id=account.id,
                session=session,
            )
            session.commit()
            # server_default/onupdate 列在 commit 后处于 expired 状态,
            # 序列化必须在 session.close() 前完成,否则 DetachedInstanceError。
            result = _serialize_binding(updated)
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/trigger-login-bindings/<uuid:binding_id>/recapture")
class TriggerLoginBindingRecaptureApi(Resource):
    @console_ns.doc("recapture_trigger_login_binding")
    @console_ns.expect(console_ns.models[TriggerLoginBindingRecapturePayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        payload = TriggerLoginBindingRecapturePayload.model_validate(console_ns.payload or {})
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            trigger = _load_trigger_or_404(tenant_id, binding.trigger_id, app_model)
            tool_id = TriggerLoginBindingService.find_tool_id_by_domain(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                registered_domain_value=binding.registered_domain,
                session=session,
            )
            if not tool_id:
                raise DeclarationNotFoundError(
                    f"no declaration available for binding.registered_domain={binding.registered_domain}"
                )
            declaration_type: Literal["forward", "exchange"] = (
                "forward" if binding.capture_source == CaptureSource.FORWARD else "exchange"
            )
            declaration = TriggerLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                tool_id=tool_id,
                declaration_type=declaration_type,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(
                    f"no x-login-{declaration_type} declaration for tool_id={tool_id}"
                )
            user_policy = (
                UserExpiresPolicy(payload.user_expires_policy) if payload.user_expires_policy is not None else None
            )
            # exchange 类型也需要从浏览器 cookie 提取 user_token(sso ticket)发起交换;
            # forward 则需要 cookies 提取声明 cookie 值。两类都要 cookies,统一注入。
            request_cookies = _request_cookies_dict()
            exchange_url = ""
            if declaration_type == "exchange":
                exchange_url = TriggerLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    trigger=trigger,
                    tool_id=tool_id,
                    session=session,
                )
            updated = TriggerLoginBindingService.recapture(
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
            # 同 PATCH/revoke:commit 后 server_default/onupdate 列 expired,
            # 序列化必须在 close 前完成。
            result = _serialize_binding(updated)
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200


@console_ns.route("/apps/<uuid:app_id>/trigger-login-bindings/<uuid:binding_id>/recapture-preview")
class TriggerLoginBindingRecapturePreviewApi(Resource):
    @console_ns.doc("preview_recapture_trigger_login_binding")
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
            trigger = _load_trigger_or_404(tenant_id, binding.trigger_id, app_model)
            tool_id = TriggerLoginBindingService.find_tool_id_by_domain(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                registered_domain_value=binding.registered_domain,
                session=session,
            )
            if not tool_id:
                raise DeclarationNotFoundError(
                    f"no declaration available for binding.registered_domain={binding.registered_domain}"
                )
            declaration_type: Literal["forward", "exchange"] = (
                "forward" if binding.capture_source == CaptureSource.FORWARD else "exchange"
            )
            declaration = TriggerLoginBindingService.load_declaration(
                tenant_id=tenant_id,
                app=app_model,
                trigger=trigger,
                tool_id=tool_id,
                declaration_type=declaration_type,
                session=session,
            )
            if declaration is None:
                raise DeclarationNotFoundError(
                    f"no x-login-{declaration_type} declaration for tool_id={tool_id}"
                )
            exchange_url = ""
            if declaration_type == "exchange":
                exchange_url = TriggerLoginBindingService.load_exchange_url(
                    tenant_id=tenant_id,
                    app=app_model,
                    trigger=trigger,
                    tool_id=tool_id,
                    session=session,
                )
            result = TriggerLoginBindingService.preview_recapture(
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
        except TriggerLoginBindingError as exc:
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


@console_ns.route("/apps/<uuid:app_id>/trigger-login-bindings/<uuid:binding_id>/recapture-confirm")
class TriggerLoginBindingRecaptureConfirmApi(Resource):
    @console_ns.doc("confirm_recapture_trigger_login_binding")
    @console_ns.doc(
        description="Two-step re-authorize step 2: consume preview_token → UPDATE the same binding row "
        "(binding_id unchanged, revoked_* cleared, item/effective refreshed)"
    )
    @console_ns.expect(console_ns.models[TriggerLoginBindingRecaptureConfirmPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def post(self, app_model: App, binding_id: str):
        payload = TriggerLoginBindingRecaptureConfirmPayload.model_validate(console_ns.payload or {})
        _, tenant_id = _current_account_and_tenant()
        session = Session(db.engine, expire_on_commit=False)
        try:
            binding = _load_binding_or_404(session, tenant_id=tenant_id, app=app_model, binding_id=str(binding_id))
            updated = TriggerLoginBindingService.confirm_recapture(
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
        except TriggerLoginBindingError as exc:
            session.rollback()
            body, code = _translate_error(exc)
            return body, code
        finally:
            session.close()
        return result, 200

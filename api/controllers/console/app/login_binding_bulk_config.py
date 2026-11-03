"""Console endpoints for App 级一键登录态授权配置 (app-bulk-login-binding, M2 配置读写)。

端点(契约 §4.1 / §4.2, TRD §4):

- ``GET  /apps/<app_id>/login-binding-bulk-config``  — 读配置 (CREDENTIAL_USE);
  未配置 → 404 ``bulk_config_not_found``。
- ``PUT  /apps/<app_id>/login-binding-bulk-config``  — upsert 写配置 (CREDENTIAL_CREATE);
  Pydantic 校验失败 → 400 ``invalid_param`` (ExternalApi ValueError 处理器);
  服务层 ``policy × custom_days`` 防御不通过 → 400 ``invalid_policy``。

**错误 envelope 约定(与行为锁定在代码级):**
console ``ExternalApi.handle_http_exception`` 的 wire ``code`` 由**异常类名
snake_case 推导**而不是 ``e.data``(``UnauthorizedAndForceLogout`` 同约定),
因此下列 HTTP 异常类命名刻意不带 ``Error`` 后缀——类名 snake_case 即契约 code。
T4 bulk-authorize 端点从本文件 import ``BulkConfigMissing`` / ``BulkDisabled``,
不要在 sibling 文件重复定义同名 envelope 类。

**Payload 边界**: 配置是运维元数据,不含 cookie / token 明文;
``extra="forbid"`` 拒绝未知字段,不扩展任何敏感字段。
"""

from __future__ import annotations

import logging
from typing import Any, Literal

from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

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
from libs.exception import BaseHTTPException
from libs.login import current_account_with_tenant, login_required
from models.app_login_binding_bulk_config import AppLoginBindingBulkConfig
from models.model import App
from models.offline_login_binding import UserExpiresPolicy
from services.offline_login_binding.bulk_config_service import (
    AppLoginBindingBulkConfigService,
    BulkConfigInvalidPolicyError,
)

logger = logging.getLogger(__name__)


# ─────── HTTP 异常(类名 snake_case = wire code, 见模块 docstring)───────


class BulkConfigNotFound(BaseHTTPException):
    """GET 未配置 — 404 ``bulk_config_not_found``。"""

    error_code = "bulk_config_not_found"
    code = 404
    description = "bulk config not found for this app"


class BulkConfigMissing(BaseHTTPException):
    """POST bulk-authorize 未配置 — 404 ``bulk_config_missing``(T4 端点消费)。"""

    error_code = "bulk_config_missing"
    code = 404
    description = "bulk config missing; configure it before running bulk authorize"


class BulkDisabled(BaseHTTPException):
    """config.enabled=False — 400 ``bulk_disabled``(T4 端点消费)。"""

    error_code = "bulk_disabled"
    code = 400
    description = "bulk authorize is disabled for this app"


class InvalidPolicy(BaseHTTPException):
    """策略与 custom_days 不配套 — 400 ``invalid_policy``。"""

    error_code = "invalid_policy"
    code = 400


# ─────── Pydantic schema(契约 §4.2)───────


class BulkConfigPayload(BaseModel):
    """PUT upsert。``default_expires_policy`` 二值与 ``UserExpiresPolicy`` 对齐。"""

    model_config = ConfigDict(extra="forbid")

    default_expires_policy: Literal["follow_cookie", "custom_days"] = Field(
        ..., description="follow_cookie: 映射 cookie 自然寿命; custom_days: 固定天数"
    )
    custom_days: int | None = Field(
        default=None, ge=1, le=90, description="policy=custom_days 时必填 (1..90),否则必须 None"
    )

    @model_validator(mode="after")
    def _check_policy_consistency(self) -> BulkConfigPayload:
        if self.default_expires_policy == "custom_days":
            if self.custom_days is None:
                raise ValueError("custom_days is required when default_expires_policy=custom_days")
        elif self.custom_days is not None:
            raise ValueError("custom_days must be null unless default_expires_policy=custom_days")
        return self


register_schema_models(console_ns, BulkConfigPayload)


# ─────── 序列化 ───────


def _serialize_config(config: AppLoginBindingBulkConfig) -> dict[str, Any]:
    """时间字段按契约: ISO8601 字符串(运维配置实体的 console 惯例;
    与 ``OfflineLoginBinding`` 实体 epoch int 形态刻意不同,见契约 §4.1 注记)。"""
    return {
        "id": config.id,
        "tenant_id": config.tenant_id,
        "app_id": config.app_id,
        "default_expires_policy": config.default_expires_policy.value,
        "custom_days": config.custom_days,
        "enabled": config.enabled,
        "enabled_remote": config.enabled_remote,
        "updated_by": config.updated_by,
        "created_at": config.created_at.isoformat() if config.created_at else None,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }


# ─────── Endpoints ───────


@console_ns.route("/apps/<uuid:app_id>/login-binding-bulk-config")
class AppLoginBindingBulkConfigApi(Resource):
    @console_ns.doc("get_login_binding_bulk_config")
    @console_ns.doc(description="Get the App-level bulk login-binding config; 404 when never configured")
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_USE)
    @get_app_model
    def get(self, app_model: App):
        _, tenant_id = current_account_with_tenant()
        with Session(db.engine, expire_on_commit=False) as session:
            config = AppLoginBindingBulkConfigService.get_by_app(
                tenant_id=str(tenant_id), app_id=app_model.id, session=session
            )
            if config is None:
                raise BulkConfigNotFound()
            return _serialize_config(config), 200

    @console_ns.doc("upsert_login_binding_bulk_config")
    @console_ns.doc(description="Upsert the App-level bulk login-binding config (create or full update)")
    @console_ns.expect(console_ns.models[BulkConfigPayload.__name__])
    @login_required
    @account_initialization_required
    @setup_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.CREDENTIAL_CREATE)
    @get_app_model
    def put(self, app_model: App):
        payload = BulkConfigPayload.model_validate(console_ns.payload)
        account, tenant_id = current_account_with_tenant()

        session = Session(db.engine, expire_on_commit=False)
        try:
            config = AppLoginBindingBulkConfigService.upsert(
                tenant_id=str(tenant_id),
                app_id=app_model.id,
                default_expires_policy=UserExpiresPolicy(payload.default_expires_policy),
                custom_days=payload.custom_days,
                updated_by=str(account.id),
                session=session,
            )
            session.commit()
            # 序列化必须在 session.close() 之前(schema 默认值经 flush/refresh 可见)
            result = _serialize_config(config)
        except BulkConfigInvalidPolicyError as exc:
            session.rollback()
            raise InvalidPolicy(str(exc)) from exc
        finally:
            session.close()
        return result, 200

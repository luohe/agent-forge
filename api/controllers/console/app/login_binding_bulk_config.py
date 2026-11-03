"""Console endpoints for App 级一键登录态授权配置 (v2 缩容, 契约 §12.1 / TRD §9)。

端点:

- ``GET  /apps/<app_id>/login-binding-bulk-config``  — 读配置 (CREDENTIAL_USE);
  未配置 → 404 ``bulk_config_not_found``。响应保持旧版全字段形状
  (``default_expires_policy / custom_days / enabled`` 冻结字段返回存量值,
  契约 §12.1 / §12.3)。
- ``PUT  /apps/<app_id>/login-binding-bulk-config``  — 写 ``enabled_remote``
  单字段 (CREDENTIAL_CREATE);``extra="forbid"`` 拒绝旧字段与未知字段 →
  400 ``invalid_param`` (ExternalApi ValueError 处理器);``StrictBool`` 拒绝
  非 JSON bool 字面量 (决策 9: 允许写 True, 远程通路实现另行立项)。

**错误 envelope 约定(与行为锁定在代码级):**
console ``ExternalApi.handle_http_exception`` 的 wire ``code`` 由**异常类名
snake_case 推导**而不是 ``e.data``(``UnauthorizedAndForceLogout`` 同约定),
因此下列 HTTP 异常类命名刻意不带 ``Error`` 后缀——类名 snake_case 即契约 code。
bulk-authorize 端点从本文件 import ``InvalidParam`` / ``InvalidPolicy``,
不要在 sibling 文件重复定义同名 envelope 类。

**v2 下线**(契约 §12.2, 随 bulk_authorize 改 items 驱动):
``BulkConfigMissing`` (``bulk_config_missing``) 与 ``BulkDisabled``
(``bulk_disabled``) 两个 wire code 删除。

**Payload 边界**: 配置是运维元数据,不含 cookie / token 明文。
"""

from __future__ import annotations

import logging
from typing import Any

from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field, StrictBool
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
from services.offline_login_binding.bulk_config_service import AppLoginBindingBulkConfigService

logger = logging.getLogger(__name__)


# ─────── HTTP 异常(类名 snake_case = wire code, 见模块 docstring)───────


class BulkConfigNotFound(BaseHTTPException):
    """GET 未配置 — 404 ``bulk_config_not_found``。"""

    error_code = "bulk_config_not_found"
    code = 404
    description = "bulk config not found for this app"


class InvalidPolicy(BaseHTTPException):
    """策略与 custom_days 不配套 — 400 ``invalid_policy``(bulk-authorize items 校验消费)。"""

    error_code = "invalid_policy"
    code = 400


class InvalidParam(BaseHTTPException):
    """items 校验失败(去重键重复 / 定位字段不命中 eligibility 行)— 400 ``invalid_param``

    (bulk-authorize 端点消费;与 ``handle_value_error`` 同源 wire code)。"""

    error_code = "invalid_param"
    code = 400


# ─────── Pydantic schema(契约 §12.1)───────


class BulkConfigPayload(BaseModel):
    """PUT upsert (v2): 仅 ``enabled_remote`` 单字段。``StrictBool`` 拒绝
    字符串/数字等非 JSON bool 值 (契约 §12.1: 非 bool → 400)。"""

    model_config = ConfigDict(extra="forbid")

    enabled_remote: StrictBool = Field(..., description="远程调用入口开关;v2 起允许写 True (决策 9)")


register_schema_models(console_ns, BulkConfigPayload)


# ─────── 序列化 ───────


def _serialize_config(config: AppLoginBindingBulkConfig) -> dict[str, Any]:
    """时间字段按契约: ISO8601 字符串(运维配置实体的 console 惯例;
    与 ``OfflineLoginBinding`` 实体 epoch int 形态刻意不同,见契约 §4.1 注记)。

    v2 响应形状保持旧版全字段 (契约 §12.1 向后兼容): 冻结字段
    (``default_expires_policy / custom_days / enabled``) 返回存量值。
    """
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
    @console_ns.doc(description="Upsert the App-level bulk login-binding config (v2: enabled_remote switch only)")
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
                enabled_remote=payload.enabled_remote,
                updated_by=str(account.id),
                session=session,
            )
            session.commit()
            # 序列化必须在 session.close() 之前(schema 默认值经 flush/refresh 可见)
            result = _serialize_config(config)
        finally:
            session.close()
        return result, 200

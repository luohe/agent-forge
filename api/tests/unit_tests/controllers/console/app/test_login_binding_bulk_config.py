"""AppLoginBindingBulkConfigApi 单测 (v2, TRD §9 / 契约 §12.1)。

覆盖:
- ``TestBulkConfigPayload``: PUT payload v2 边界 — 仅 ``enabled_remote`` 单字段,
  ``extra="forbid"`` 拒绝旧字段 (``default_expires_policy / custom_days``) 与未知字段;
  ``StrictBool`` 拒绝字符串/数字 (契约 §12.1: 非 bool → 400)。冒泡形态为
  ``ValueError``,HTTP 层由 ``handle_value_error`` 翻译 400 ``invalid_param``。
- ``TestBulkConfigHandlers``: ``unwrap`` decorator 链后直接调 handler,真实
  SQLite 走 service;PUT 允许写 ``enabled_remote=True`` 并持久化 (决策 9),
  响应保持旧版全字段形状 (冻结字段返回存量值)。
- ``TestHttpErrorWireEnvelope``: 真实 ``ExternalApi`` 进程内渲染,锁定
  **类名 snake_case == wire ``code``** 这一命名约定;v2 下线
  ``BulkConfigMissing`` / ``BulkDisabled`` 两个类。
"""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import Blueprint, Flask
from flask_restx import Resource
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

# 注意:必须用 from-import 形态 — ``controllers.console`` 的 __init__ 执行
# ``from .app import app`` 后,包属性 ``controllers.console.app`` 被重绑定为
# ``controllers.console.app.app`` 子模块;``import a.b.c.d as x`` 的 IMPORT_FROM
# 属性链会拿到 app.py 而非 app 包,导致子模块解析失败。
from controllers.console.app import login_binding_bulk_config as bulk_config_controller
from controllers.console.app.login_binding_bulk_config import (
    AppLoginBindingBulkConfigApi,
    BulkConfigNotFound,
    BulkConfigPayload,
    InvalidParam,
    InvalidPolicy,
)
from libs.external_api import ExternalApi
from models.app_login_binding_bulk_config import AppLoginBindingBulkConfig

# v2 论证: 下线类不再从 controller 模块导出 — 若被误复活 import 会 NameError,
# 由 pydantic 边界与 wire envelope 用例间接锁定。

# ─────── 工具 ───────


def _wire_endpoint_sessions(monkeypatch: pytest.MonkeyPatch, session_factory: sessionmaker[Session]) -> str:
    """把 controller 模块内的 ``Session`` 与 ``current_account_with_tenant`` 替换到测试基建。

    ``db.engine`` 在 ``Session(db.engine, ...)`` 调用点是**实参先求值**的表达式,
    裸 Flask app 未注册 flask_sqlalchemy 扩展,故连 ``db`` 一并 stub 掉;
    真正的 Session 一律由 ``_sqlite_session_factory`` 提供。
    """
    tenant_id = str(uuid4())

    monkeypatch.setattr(bulk_config_controller, "db", SimpleNamespace(engine=None))
    monkeypatch.setattr(
        bulk_config_controller,
        "Session",
        lambda *args, **kwargs: session_factory(),
    )
    monkeypatch.setattr(
        bulk_config_controller,
        "current_account_with_tenant",
        lambda: (SimpleNamespace(id=str(uuid4())), tenant_id),
    )
    return tenant_id


def _row_count(session: Session, *, tenant_id: str, app_id: str) -> int:
    return session.execute(
        select(func.count())
        .select_from(AppLoginBindingBulkConfig)
        .where(
            AppLoginBindingBulkConfig.tenant_id == tenant_id,
            AppLoginBindingBulkConfig.app_id == app_id,
        )
    ).scalar_one()


# ─────── Pydantic 边界 (payload v2: enabled_remote 单字段) ───────


class TestBulkConfigPayload:
    @pytest.mark.parametrize("value", [True, False])
    def test_boolean_enabled_remote_accepted(self, value: bool) -> None:
        payload = BulkConfigPayload.model_validate({"enabled_remote": value})
        assert payload.enabled_remote is value

    def test_missing_enabled_remote_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({})

    @pytest.mark.parametrize("value", ["true", "false", 1, 0, "yes"])
    def test_non_bool_enabled_remote_rejected(self, value: object) -> None:
        """StrictBool: 契约 §12.1 要求非 JSON bool 字面量 → 400 ``invalid_param``。"""
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"enabled_remote": value})

    @pytest.mark.parametrize(
        "legacy",
        [
            "default_expires_policy",
            "custom_days",
            "enabled",
        ],
    )
    def test_legacy_fields_forbidden(self, legacy: str) -> None:
        """v1 字段一律走 ``extra="forbid"`` → ValidationError → 400 ``invalid_param``。"""
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"enabled_remote": False, legacy: None})

    def test_unknown_field_forbidden(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"enabled_remote": True, "wrapped_capture": "none-your-business"})


# ─────── handler 行为(unwrap decorator 链)───────


class TestBulkConfigHandlers:
    def test_get_without_config_raises_not_found(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        api = AppLoginBindingBulkConfigApi()
        with app.test_request_context(f"/apps/{uuid4()}/login-binding-bulk-config"):
            with pytest.raises(BulkConfigNotFound) as exc_info:
                unwrap(api.get)(api, app_model=SimpleNamespace(id=str(uuid4())))
        assert exc_info.value.code == 404
        assert exc_info.value.error_code == "bulk_config_not_found"

    def test_put_enabled_remote_true_persists_and_get_returns_full_shape(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        """决策 9: 允许写 ``enabled_remote=True``;响应保持旧版全字段形状,
        冻结字段返回存量值 (首个新行落 ``follow_cookie`` 占位)。"""
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()

        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config", method="PUT", json={"enabled_remote": True}
        ):
            result, status = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert result["app_id"] == app_id
        assert result["tenant_id"] == tenant_id
        assert result["enabled_remote"] is True
        # 冻结字段: 存量值占位形态, 契约 §12.1 形状向后兼容
        assert result["default_expires_policy"] == "follow_cookie"
        assert result["custom_days"] is None
        assert result["enabled"] is True
        # 契约 §4.1: 时间字段 ISO8601 字符串(非 epoch int)
        assert isinstance(result["created_at"], str) and "T" in result["created_at"]
        assert isinstance(result["updated_at"], str) and "T" in result["updated_at"]

        with app.test_request_context(f"/apps/{app_id}/login-binding-bulk-config"):
            got, status = unwrap(api.get)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert got["id"] == result["id"]
        assert got["enabled_remote"] is True

    def test_put_twice_upserts_single_row(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()

        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json={"enabled_remote": True},
        ):
            unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json={"enabled_remote": False},
        ):
            result, _ = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))

        assert result["enabled_remote"] is False
        with sqlite_session_factory() as session:
            assert _row_count(session, tenant_id=tenant_id, app_id=app_id) == 1

    def test_put_pydantic_invalid_body_raises_value_error(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        api = AppLoginBindingBulkConfigApi()
        with app.test_request_context(
            f"/apps/{uuid4()}/login-binding-bulk-config",
            method="PUT",
            json={"enabled_remote": False, "default_expires_policy": "follow_cookie"},  # 旧字段
        ):
            with pytest.raises(ValueError):  # ValidationError ⊆ ValueError → HTTP 层 400 invalid_param
                unwrap(api.put)(api, app_model=SimpleNamespace(id=str(uuid4())))


# ─────── wire envelope: 类名 snake_case == code 锁定 ───────


@pytest.mark.parametrize(
    ("exc_cls", "expected_code", "expected_status"),
    [
        (BulkConfigNotFound, "bulk_config_not_found", 404),
        (InvalidPolicy, "invalid_policy", 400),
        (InvalidParam, "invalid_param", 400),
    ],
)
def test_http_error_classes_render_contract_codes(
    exc_cls: type[Exception], expected_code: str, expected_status: int
) -> None:
    """真实 ExternalApi 进程内渲染:wire ``code`` 来自类名 snake_case,
    重命名类即破坏契约(前端按字面量判别)。"""
    app = Flask(__name__)
    bp = Blueprint("test", __name__)
    api = ExternalApi(bp)

    @api.route("/boom")
    class Boom(Resource):  # type: ignore
        def get(self):  # type: ignore
            raise exc_cls()

    app.register_blueprint(bp, url_prefix="/api")
    res = app.test_client().get("/api/boom")

    assert res.status_code == expected_status
    body = res.get_json()
    assert body["code"] == expected_code
    assert body["status"] == expected_status


def test_validation_error_routes_to_400_invalid_param_handler() -> None:
    """``ValidationError`` 是 ``ValueError`` 子类,保证落到
    ``handle_value_error``(400 invalid_param)而非 500。"""
    assert issubclass(ValidationError, ValueError)

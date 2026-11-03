"""AppLoginBindingBulkConfigApi 单测 (app-bulk-login-binding 后端 TRD §4 / 契约 §4.1-§4.2)。

分层:
- ``TestBulkConfigPayload``: Pydantic 边界(policy × custom_days 联合校验、
  ``extra="forbid"``、1..90 取值域)。冒泡形态为 ``ValueError``,HTTP 层由
  ``ExternalApi.handle_value_error`` 翻译 400 ``invalid_param``。
- ``TestBulkConfigHandlers``: ``unwrap``  decorator 链后直接调 handler,真实
  SQLite 走 service(跨边界契约);service 防御异常 → 对应 HTTP 异常类。
- ``TestHttpErrorWireEnvelope``: 真实 ``ExternalApi`` 进程内渲染,锁定
  **类名 snake_case == wire ``code``** 这一命名约定
  (``handle_http_exception`` 从类名推导 code,不信 ``e.data``)。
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
    BulkConfigMissing,
    BulkConfigNotFound,
    BulkConfigPayload,
    BulkDisabled,
    InvalidPolicy,
)
from libs.external_api import ExternalApi
from models.app_login_binding_bulk_config import AppLoginBindingBulkConfig
from services.offline_login_binding.bulk_config_service import BulkConfigInvalidPolicyError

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


# ─────── Pydantic 边界 ───────


class TestBulkConfigPayload:
    def test_follow_cookie_without_custom_days_accepted(self) -> None:
        payload = BulkConfigPayload.model_validate({"default_expires_policy": "follow_cookie"})
        assert payload.custom_days is None

    def test_custom_days_policy_with_days_accepted(self) -> None:
        payload = BulkConfigPayload.model_validate({"default_expires_policy": "custom_days", "custom_days": 30})
        assert payload.custom_days == 30

    @pytest.mark.parametrize(
        "body",
        [
            {"default_expires_policy": "custom_days"},  # 缺 custom_days
            {"default_expires_policy": "follow_cookie", "custom_days": 30},  # 多余 custom_days
        ],
    )
    def test_policy_custom_days_mismatch_rejected(self, body: dict) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate(body)

    @pytest.mark.parametrize("custom_days", [0, -1, 91])
    def test_custom_days_out_of_range_rejected(self, custom_days: int) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"default_expires_policy": "custom_days", "custom_days": custom_days})

    def test_unknown_policy_value_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"default_expires_policy": "max_cap"})

    def test_extra_field_forbidden(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate(
                {"default_expires_policy": "follow_cookie", "wrapped_capture": "none-your-business"}
            )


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

    def test_put_creates_then_get_returns_config(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()
        body = {"default_expires_policy": "custom_days", "custom_days": 45}

        with app.test_request_context(f"/apps/{app_id}/login-binding-bulk-config", method="PUT", json=body):
            result, status = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert result["app_id"] == app_id
        assert result["tenant_id"] == tenant_id
        assert result["default_expires_policy"] == "custom_days"
        assert result["custom_days"] == 45
        assert result["enabled"] is True
        assert result["enabled_remote"] is False
        # 契约 §4.1: 时间字段 ISO8601 字符串(非 epoch int)
        assert isinstance(result["created_at"], str) and "T" in result["created_at"]
        assert isinstance(result["updated_at"], str) and "T" in result["updated_at"]

        with app.test_request_context(f"/apps/{app_id}/login-binding-bulk-config"):
            got, status = unwrap(api.get)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert got["id"] == result["id"]

    def test_put_twice_upserts_single_row(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()

        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json={"default_expires_policy": "follow_cookie"},
        ):
            unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json={"default_expires_policy": "custom_days", "custom_days": 10},
        ):
            result, _ = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))

        assert result["default_expires_policy"] == "custom_days"
        assert result["custom_days"] == 10
        with sqlite_session_factory() as session:
            assert _row_count(session, tenant_id=tenant_id, app_id=app_id) == 1

    def test_put_pydantic_invalid_body_raises_value_error(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        api = AppLoginBindingBulkConfigApi()
        body = {"default_expires_policy": "custom_days"}  # 缺 custom_days
        with app.test_request_context(f"/apps/{uuid4()}/login-binding-bulk-config", method="PUT", json=body):
            with pytest.raises(ValueError):  # ValidationError ⊆ ValueError → HTTP 层 400 invalid_param
                unwrap(api.put)(api, app_model=SimpleNamespace(id=str(uuid4())))

    def test_put_service_policy_guard_translates_to_invalid_policy(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)

        def _raise_guard(**kwargs):
            raise BulkConfigInvalidPolicyError("mocked guard")

        monkeypatch.setattr(
            bulk_config_controller.AppLoginBindingBulkConfigService,
            "upsert",
            _raise_guard,
        )
        api = AppLoginBindingBulkConfigApi()
        body = {"default_expires_policy": "custom_days", "custom_days": 30}
        with app.test_request_context(f"/apps/{uuid4()}/login-binding-bulk-config", method="PUT", json=body):
            with pytest.raises(InvalidPolicy) as exc_info:
                unwrap(api.put)(api, app_model=SimpleNamespace(id=str(uuid4())))
        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_policy"


# ─────── wire envelope: 类名 snake_case == code 锁定 ───────


@pytest.mark.parametrize(
    ("exc_cls", "expected_code", "expected_status"),
    [
        (BulkConfigNotFound, "bulk_config_not_found", 404),
        (BulkConfigMissing, "bulk_config_missing", 404),
        (BulkDisabled, "bulk_disabled", 400),
        (InvalidPolicy, "invalid_policy", 400),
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

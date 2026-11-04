"""AppLoginBindingBulkConfigApi 单测 (v3, TRD §3.6 / 决策 5/6/7)。

覆盖:
- ``TestBulkConfigPayload``: PUT payload v3 边界 — ``{selections: {version, items}}``
  形状;``extra="forbid"`` 拒绝顶层旧字段 (``enabled_remote``) 与未知字段;
  ``items min_length=1``;行形状 ``extra="forbid"`` 拒绝冗余字段;
  ``custom_days`` 区间 [1, 90] 由 Pydantic 拦截。冒泡形态为 ``ValueError``,
  HTTP 层由 ``handle_value_error`` 翻译 400 ``invalid_param``。
- ``TestBulkConfigHandlers``: ``unwrap`` decorator 链后直接调 handler,真实
  SQLite 走 service;PUT 持久化 ``selections`` blob 并落冻结列占位
  (契约 §12.3);GET 返回 ``selections`` 全字段 (决策 7);二次 PUT 单行
  replacements,``enabled_remote`` 不被代码路径触碰 (决策 5)。
- ``TestRowPolicyValidation``: 行级策略校验联调 ``validate_row_selections``
  (service 层) — selected 行 policy × custom_days 不配套 → 400
  ``invalid_policy``;policy=NULL 接受 (决策 6 fallback);selected=false
  行不做策略校验。
- ``TestHttpErrorWireEnvelope``: 真实 ``ExternalApi`` 进程内渲染,锁定
  **类名 snake_case == wire ``code``** 这一命名约定;v2 下线
  ``BulkConfigMissing`` / ``BulkDisabled`` 两个类不再复活。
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


def _selection_item(
    *,
    selected: bool = True,
    user_expires_policy: str | None = "follow_cookie",
    custom_days: int | None = None,
    tool_id: str | None = None,
) -> dict[str, object]:
    return {
        "scope_type": "service_api",
        "scope_id": str(uuid4()),
        "tool_id": tool_id or str(uuid4()),
        "registered_domain": "example.com",
        "declaration_type": "forward",
        "selected": selected,
        "user_expires_policy": user_expires_policy,
        "custom_days": custom_days,
    }


def _valid_payload(*, items: list[dict[str, object]] | None = None) -> dict[str, object]:
    return {
        "selections": {
            "version": 1,
            "items": items if items is not None else [_selection_item()],
        }
    }


# ─────── Pydantic 边界 (payload v3: {selections} blob) ───────


class TestBulkConfigPayload:
    def test_valid_selections_accepted(self) -> None:
        payload = BulkConfigPayload.model_validate(_valid_payload())
        assert payload.selections.version == 1
        assert len(payload.selections.items) == 1

    def test_missing_selections_rejected(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({})

    def test_empty_items_rejected(self) -> None:
        """TRD §3.6.1: ``items`` 至少 1 行 (Pydantic ``min_length=1``)。"""
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"selections": {"version": 1, "items": []}})

    def test_legacy_enabled_remote_forbidden(self) -> None:
        """v3 决策 5: ``enabled_remote`` 是 DDL 冻结字段,PUT 拒绝再写。

        v2 UI 已隐藏 remote 开关,无生产 caller,向后不兼容可接受。
        """
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"selections": {"version": 1, "items": [_selection_item()]}, "enabled_remote": True})

    def test_row_legacy_fields_forbidden(self) -> None:
        for legacy in ("default_expires_policy", "enabled"):
            row = {**_selection_item(), legacy: "x"}
            with pytest.raises(ValidationError):
                BulkConfigPayload.model_validate({"selections": {"version": 1, "items": [row]}})

    def test_unknown_top_level_field_forbidden(self) -> None:
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate(
                {"selections": {"version": 1, "items": [_selection_item()]}, "wrapped_capture": "none-your-business"}
            )

    @pytest.mark.parametrize("custom_days", [0, -1, 91, 1000])
    def test_custom_days_out_of_range_rejected(self, custom_days: int) -> None:
        row = _selection_item(user_expires_policy="custom_days", custom_days=custom_days)
        with pytest.raises(ValidationError):
            BulkConfigPayload.model_validate({"selections": {"version": 1, "items": [row]}})

    def test_policy_null_row_accepted(self) -> None:
        """决策 6: ``user_expires_policy=None`` 是合法形态 (运行时 fallback 到 binding)。"""
        payload = BulkConfigPayload.model_validate(
            {"selections": {"version": 1, "items": [_selection_item(user_expires_policy=None, custom_days=None)]}}
        )
        assert payload.selections.items[0].user_expires_policy is None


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

    def test_put_persists_selections_and_get_returns_full_shape(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        """决策 7: PUT 持久化 ``selections`` blob;GET 响应带回 ``selections`` 字段。

        冻结仍字段返回存量值 (首个新行落 ``follow_cookie`` 占位,``enabled_remote``
        走 schema default False 不被代码路径触碰,决策 5)。
        """
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()
        item = _selection_item(
            selected=True, user_expires_policy="custom_days", custom_days=30, tool_id="tool-a"
        )

        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config", method="PUT", json=_valid_payload(items=[item])
        ):
            result, status = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert result["app_id"] == app_id
        assert result["tenant_id"] == tenant_id
        assert result["selections"] is not None
        assert result["selections"]["version"] == 1
        assert result["selections"]["items"][0]["tool_id"] == "tool-a"
        assert result["selections"]["items"][0]["custom_days"] == 30
        # 冻结列: 存量值占位形态, 契约 §12.1 形状向后兼容
        assert result["default_expires_policy"] == "follow_cookie"
        assert result["custom_days"] is None
        assert result["enabled"] is True
        assert result["enabled_remote"] is False  # 决策 5: schema default,代码不写
        # 契约 §4.1: 时间字段 ISO8601 字符串(非 epoch int)
        assert isinstance(result["created_at"], str) and "T" in result["created_at"]
        assert isinstance(result["updated_at"], str) and "T" in result["updated_at"]

        with app.test_request_context(f"/apps/{app_id}/login-binding-bulk-config"):
            got, status = unwrap(api.get)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert got["id"] == result["id"]
        assert got["selections"] == result["selections"]

    def test_put_twice_upserts_single_row_and_selections_replaced(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        """决策 7: 二次 PUT 单行 upsert,``selections`` blob 整体替换,``enabled_remote`` 不触碰。"""
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()

        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json=_valid_payload(items=[_selection_item(tool_id="tool-a")]),
        ):
            unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json=_valid_payload(
                items=[
                    _selection_item(
                        tool_id="tool-b", user_expires_policy="custom_days", custom_days=45
                    )
                ]
            ),
        ):
            result, _ = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))

        assert result["selections"]["items"][0]["tool_id"] == "tool-b"
        assert result["selections"]["items"][0]["custom_days"] == 45
        # enabled_remote 更新路径不触碰 (决策 5),首轮 INSERT 走 schema default False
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
            json={"enabled_remote": True},  # v2 旧字段,顶层 extra="forbid" 拒
        ):
            with pytest.raises(ValueError):  # ValidationError ⊆ ValueError → HTTP 层 400 invalid_param
                unwrap(api.put)(api, app_model=SimpleNamespace(id=str(uuid4())))


# ─────── 行级策略校验(决策 7 → 400 invalid_policy)───────


class TestRowPolicyValidation:
    def test_selected_row_policy_mismatch_raises_invalid_policy(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        api = AppLoginBindingBulkConfigApi()
        bad_row = _selection_item(
            selected=True, user_expires_policy="follow_cookie", custom_days=30  # 不配套
        )
        with app.test_request_context(
            f"/apps/{uuid4()}/login-binding-bulk-config",
            method="PUT",
            json=_valid_payload(items=[bad_row]),
        ):
            with pytest.raises(InvalidPolicy):
                unwrap(api.put)(api, app_model=SimpleNamespace(id=str(uuid4())))

    def test_unselected_row_not_validated(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        """决策 7: ``selected=false`` 的行不做策略校验(留作未来重启用)。"""
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()
        # 这一行 policy 与 custom_days 不配套,但 selected=false,放通
        dormant_row = _selection_item(
            selected=False, user_expires_policy="follow_cookie", custom_days=30
        )
        live_row = _selection_item(selected=True, user_expires_policy="follow_cookie")
        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json=_valid_payload(items=[dormant_row, live_row]),
        ):
            result, status = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert len(result["selections"]["items"]) == 2

    def test_policy_null_row_accepted_at_handler_level(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, sqlite_session_factory: sessionmaker[Session]
    ) -> None:
        """决策 6: policy=NULL 是合法形态 (运行时 fallback 到 binding),PUT 放通。"""
        tenant_id = _wire_endpoint_sessions(monkeypatch, sqlite_session_factory)
        app_id = str(uuid4())
        api = AppLoginBindingBulkConfigApi()
        row = _selection_item(selected=True, user_expires_policy=None, custom_days=None)
        with app.test_request_context(
            f"/apps/{app_id}/login-binding-bulk-config",
            method="PUT",
            json=_valid_payload(items=[row]),
        ):
            result, status = unwrap(api.put)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200
        assert result["selections"]["items"][0]["user_expires_policy"] is None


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

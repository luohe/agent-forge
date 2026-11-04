"""按 scope 一键授权 console 端点单测 (v3.5)。

覆盖两个无 body 端点:

- ``POST /apps/<id>/offline-login-bindings/bulk-authorize/service-api``
- ``POST /apps/<id>/offline-login-bindings/bulk-authorize/triggers``

断言面:

- ``build_scope_bulk_items`` 收到正确的 ``scope_type`` / tenant / cookies,
  展开出的 items 原样透传给 ``OfflineLoginBindingService.bulk_authorize``;
- 聚合结果原样序列化 (summary + succeeded[] + failed[], epoch int),
  ``session.commit`` 恰好一次;
- 错误翻译: ``ScopeBulkItemsError`` → 400 ``invalid_param``;
  ``BulkConfigInvalidPolicyError`` → 400 ``invalid_policy``;
  ``BulkItemsDuplicateError`` / ``BulkItemNotEligibleError`` → 400 ``invalid_param``;
  三类均 rollback 一次、commit 零次;
- ``TestHttpErrorWireEnvelope``: ``InvalidParam`` / ``InvalidPolicy`` 从被删的
  ``login_binding_bulk_config`` 迁入本模块,锁定**类名 snake_case == wire code**。

形态: ``unwrap`` decorator 链后直接调 handler;service 面由 monkeypatch 替身
(行级行为已由 ``test_bulk_authorize.py`` / ``test_scope_bulk_items.py`` 锁定,
此处只测 controller 传输+翻译);``Session`` 用提交计数哨兵。

注意 import 形态: 必须 ``from controllers.console.app import <module>``
—— ``import a.b.c.d as x`` 的 IMPORT_FROM 属性链会被 ``console/__init__`` 里
``from .app import app`` 的包属性重绑定绊倒。
"""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import Blueprint, Flask
from flask_restx import Resource

from controllers.console.app import offline_login_bindings as bulk_module
from libs.external_api import ExternalApi
from models.offline_login_binding import OfflineLoginBindingScope
from services.offline_login_binding.scope_bulk_items import ScopeBulkItemsError
from services.offline_login_binding.service import (
    BulkAuthorizeResult,
    BulkConfigInvalidPolicyError,
    BulkItemNotEligibleError,
    BulkItemsDuplicateError,
    BulkRowFailure,
    BulkRowSuccess,
    OfflineLoginBindingService,
)

_SCOPE_API = OfflineLoginBindingScope.SERVICE_API
_TRIGGER = OfflineLoginBindingScope.TRIGGER

# ─────── 哨兵 session(替代 SQLite: 只断言事务边界, 不涉及 ORM) ───────


class _SpySession:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        self.closes += 1


def _wire(monkeypatch: pytest.MonkeyPatch) -> tuple[_SpySession, str, SimpleNamespace]:
    spy = _SpySession()
    tenant_id = str(uuid4())
    account = SimpleNamespace(id=str(uuid4()))
    monkeypatch.setattr(bulk_module, "db", SimpleNamespace(engine=None))
    monkeypatch.setattr(bulk_module, "Session", lambda *args, **kwargs: spy)
    monkeypatch.setattr(bulk_module, "current_account_with_tenant", lambda: (account, tenant_id))
    return spy, tenant_id, account


def _stub_build_items(monkeypatch: pytest.MonkeyPatch, captured: dict, *, items=None, raises=None):
    def _fake(**kwargs):
        captured["build"] = kwargs
        if raises is not None:
            raise raises
        return items if items is not None else [SimpleNamespace(tag="item")]

    monkeypatch.setattr(bulk_module, "build_scope_bulk_items", _fake)


def _stub_bulk_authorize(monkeypatch: pytest.MonkeyPatch, captured: dict, *, result=None, raises=None):
    def _fake(**kwargs):
        captured["authorize"] = kwargs
        if raises is not None:
            raise raises
        return result

    monkeypatch.setattr(OfflineLoginBindingService, "bulk_authorize", staticmethod(_fake))


def _success_result(app_id: str) -> BulkAuthorizeResult:
    return BulkAuthorizeResult(
        total_rows=1,
        succeeded=[
            BulkRowSuccess(
                scope_type=_SCOPE_API,
                scope_id=app_id,
                tool_id="tool-1",
                tool_title="Tool One",
                registered_domain="alpha.io",
                binding_id="bind-1",
                effective_expires_at=1_800_000_000,
            )
        ],
        failed=[],
        duration_ms=12,
    )


def _partial_failure_result() -> BulkAuthorizeResult:
    return BulkAuthorizeResult(
        total_rows=1,
        succeeded=[],
        failed=[
            BulkRowFailure(
                scope_type=_TRIGGER,
                scope_id="trg-2",
                tool_id="tool-3",
                tool_title="Tool Three",
                registered_domain="gamma.io",
                reason_code="missing_cookie",
                message="cookie ghost not in request",
            )
        ],
        duration_ms=34,
    )


_ENDPOINT_CLASSES = [
    (bulk_module.OfflineLoginBindingServiceApiBulkAuthorizeApi, "service-api", _SCOPE_API),
    (bulk_module.OfflineLoginBindingTriggerBulkAuthorizeApi, "triggers", _TRIGGER),
]

# ─────── 200 路径 ───────


class TestScopeBulkAuthorizeSuccess:
    @pytest.mark.parametrize(("cls", "slug", "expected_scope"), _ENDPOINT_CLASSES)
    def test_scope_expansion_items_flow_and_serialization(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, cls, slug: str, expected_scope
    ) -> None:
        spy, tenant_id, account = _wire(monkeypatch)
        app_id = str(uuid4())
        sentinel_items = [SimpleNamespace(tag=f"{slug}-item")]
        captured: dict = {}
        _stub_build_items(monkeypatch, captured, items=sentinel_items)
        _stub_bulk_authorize(monkeypatch, captured, result=_success_result(app_id))

        api = cls()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize/{slug}",
            method="POST",
            headers={"Cookie": "thor=s3cr3t"},
        ):
            body, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert status == 200
        # build 侧传输: scope 由 URL 段决定, cookies 全量透传
        build_kwargs = captured["build"]
        assert build_kwargs["scope_type"] is expected_scope
        assert build_kwargs["tenant_id"] == tenant_id
        assert build_kwargs["cookies"] == {"thor": "s3cr3t"}
        assert build_kwargs["session"] is spy
        # authorize 侧: items 原样透传,不重新组装
        authorize_kwargs = captured["authorize"]
        assert authorize_kwargs["items"] is sentinel_items
        assert authorize_kwargs["account"] is account
        assert authorize_kwargs["cookies"] == {"thor": "s3cr3t"}
        # 响应: 与契约 §4.2 同形
        assert body["summary"] == {"total_rows": 1, "succeeded": 1, "failed": 0, "duration_ms": 12}
        assert body["succeeded"][0] == {
            "scope_type": "service_api",
            "scope_id": app_id,
            "tool_id": "tool-1",
            "tool_title": "Tool One",
            "registered_domain": "alpha.io",
            "binding_id": "bind-1",
            "effective_expires_at": 1_800_000_000,
        }
        assert spy.commits == 1
        assert spy.rollbacks == 0
        assert spy.closes == 1

    def test_partial_failure_aggregated_in_200(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_build_items(monkeypatch, {})
        _stub_bulk_authorize(monkeypatch, {}, result=_partial_failure_result())

        api = bulk_module.OfflineLoginBindingTriggerBulkAuthorizeApi()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize/triggers", method="POST"
        ):
            body, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert status == 200
        assert body["summary"]["failed"] == 1
        assert body["failed"][0] == {
            "scope_type": "trigger",
            "scope_id": "trg-2",
            "tool_id": "tool-3",
            "tool_title": "Tool Three",
            "registered_domain": "gamma.io",
            "reason_code": "missing_cookie",
            "message": "cookie ghost not in request",
        }
        assert "binding_id" not in body["failed"][0]
        assert spy.commits == 1  # 部分失败仍整体提交成功行

    def test_no_body_needed(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        """v3.5 端点无 request body — 带 body 也不影响 (不像 v2 走 Pydantic)。"""
        _wire(monkeypatch)
        app_id = str(uuid4())
        captured: dict = {}
        _stub_build_items(monkeypatch, captured)
        _stub_bulk_authorize(monkeypatch, captured, result=_success_result(app_id))

        api = bulk_module.OfflineLoginBindingServiceApiBulkAuthorizeApi()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize/service-api", method="POST"
        ):
            _, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))
        assert status == 200


# ─────── 错误翻译 (rollback + 专属 HTTP code) ───────


class TestScopeBulkAuthorizeErrors:
    def test_empty_scope_raises_invalid_param_and_rolls_back(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        authorize_called: dict = {}
        _stub_build_items(monkeypatch, {}, raises=ScopeBulkItemsError("no eligible rows for scope=service_api"))
        _stub_bulk_authorize(monkeypatch, authorize_called)

        api = bulk_module.OfflineLoginBindingServiceApiBulkAuthorizeApi()
        with pytest.raises(bulk_module.InvalidParam) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize/service-api", method="POST"
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_param"
        assert "authorize" not in authorize_called  # 展开失败,捕获不应触达
        assert spy.rollbacks == 1
        assert spy.commits == 0
        assert spy.closes == 1

    def test_invalid_policy_error_translates_400_and_rolls_back(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_build_items(monkeypatch, {})
        _stub_bulk_authorize(monkeypatch, {}, raises=BulkConfigInvalidPolicyError("policy mismatch"))

        api = bulk_module.OfflineLoginBindingTriggerBulkAuthorizeApi()
        with pytest.raises(bulk_module.InvalidPolicy) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize/triggers", method="POST"
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_policy"
        assert spy.rollbacks == 1
        assert spy.commits == 0

    @pytest.mark.parametrize(
        "error",
        [
            BulkItemsDuplicateError("duplicate key"),
            BulkItemNotEligibleError("no eligible row"),
        ],
    )
    def test_items_param_errors_translate_400_invalid_param_and_rolls_back(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_build_items(monkeypatch, {})
        _stub_bulk_authorize(monkeypatch, {}, raises=error)

        api = bulk_module.OfflineLoginBindingServiceApiBulkAuthorizeApi()
        with pytest.raises(bulk_module.InvalidParam) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize/service-api", method="POST"
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_param"
        assert spy.rollbacks == 1
        assert spy.commits == 0


# ─────── wire envelope: 类名 snake_case == code 锁定 ───────


@pytest.mark.parametrize(
    ("exc_cls", "expected_code", "expected_status"),
    [
        (bulk_module.InvalidParam, "invalid_param", 400),
        (bulk_module.InvalidPolicy, "invalid_policy", 400),
    ],
)
def test_http_error_classes_render_contract_codes(
    exc_cls: type[Exception], expected_code: str, expected_status: int
) -> None:
    """真实 ExternalApi 进程内渲染:wire ``code`` 来自类名 snake_case。

    这两个类从已删的 ``login_binding_bulk_config`` 迁入本模块,重命名即破坏契约。
    """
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

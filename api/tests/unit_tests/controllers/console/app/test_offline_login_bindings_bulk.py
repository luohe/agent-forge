"""OfflineLoginBindingBulkAuthorizeApi 单测 (v2, TRD §9 / 契约 §12.2)。

覆盖:
- POST 200: payload v2 ``items`` (每行 scope_type / scope_id / tool_id /
  registered_domain / declaration_type / user_expires_policy / custom_days),
  Pydantic → ``BulkAuthorizeItem`` 类型转换 (枚举化) 原样进入
  ``OfflineLoginBindingService.bulk_authorize``;聚合结果原样序列化
  (summary + succeeded[] + failed[], scope_type 枚举字面量, epoch int),
  ``session.commit`` 恰好一次且无 rollback。
- 空 items: ``items: []`` 合法 → 200 ``total_rows=0`` (不视为缺省);
  缺 ``items`` 键 / 未知字段 / custom_days 越界 → ValidationError →
  HTTP 层 400 ``invalid_param`` (handler 直测下表现为 ValueError 冒泡)。
- 服务层错误翻译: ``BulkConfigInvalidPolicyError`` → 400 ``invalid_policy``
  且 rollback 一次、commit 零次;``BulkItemsDuplicateError`` /
  ``BulkItemNotEligibleError`` → 400 ``invalid_param`` 同理。
- v1 的 ``BulkConfigMissingError``/``BulkDisabledError`` 翻译路径已下线
  (成对 wire code ``bulk_config_missing``/``bulk_disabled`` 删除)。

形态与 ``test_login_binding_bulk_config.py`` 一致: ``unwrap`` decorator 链后直接调
handler;service 面由类级 monkeypatch 替身 (行级行为已由
``test_bulk_authorize.py`` 锁定, 此处只测 controller 传输+翻译);``Session`` 用
提交计数哨兵, 便于断言 commit/rollback/close 次数。

注意 import 形态 (修订记录 M11): 必须 ``from controllers.console.app import <module>``
—— ``import a.b.c.d as x`` 的 IMPORT_FROM 属性链会被 ``console/__init__`` 里
``from .app import app`` 的包属性重绑定绊倒。
"""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flask import Flask
from pydantic import ValidationError

from controllers.console.app import offline_login_bindings as bulk_module
from controllers.console.app.login_binding_bulk_config import InvalidParam, InvalidPolicy
from models.offline_login_binding import OfflineLoginBindingScope, UserExpiresPolicy
from services.offline_login_binding.bulk_config_service import BulkConfigInvalidPolicyError
from services.offline_login_binding.service import (
    BulkAuthorizeResult,
    BulkItemNotEligibleError,
    BulkItemsDuplicateError,
    BulkRowFailure,
    BulkRowSuccess,
    OfflineLoginBindingService,
)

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


def _stub_bulk_authorize(
    monkeypatch: pytest.MonkeyPatch, captured: dict, *, result=None, raises: Exception | None = None
):
    def _fake(**kwargs):
        captured.update(kwargs)
        if raises is not None:
            raise raises
        return result

    monkeypatch.setattr(OfflineLoginBindingService, "bulk_authorize", staticmethod(_fake))


def _two_items_body(app_id: str) -> dict:
    return {
        "items": [
            {
                "scope_type": "service_api",
                "scope_id": app_id,
                "tool_id": "tool-1",
                "registered_domain": "alpha.io",
                "declaration_type": "forward",
                "user_expires_policy": "follow_cookie",
            },
            {
                "scope_type": "trigger",
                "scope_id": "trg-1",
                "tool_id": "tool-2",
                "registered_domain": "beta.io",
                "declaration_type": "exchange",
                "user_expires_policy": "custom_days",
                "custom_days": 45,
            },
        ]
    }


def _all_success_result(app_id: str) -> BulkAuthorizeResult:
    return BulkAuthorizeResult(
        total_rows=2,
        succeeded=[
            BulkRowSuccess(
                scope_type=OfflineLoginBindingScope.SERVICE_API,
                scope_id=app_id,
                tool_id="tool-1",
                tool_title="Tool One",
                registered_domain="alpha.io",
                binding_id="bind-1",
                effective_expires_at=1_800_000_000,
            ),
            BulkRowSuccess(
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id="trg-1",
                tool_id="tool-2",
                tool_title="Tool Two",
                registered_domain="beta.io",
                binding_id="bind-2",
                effective_expires_at=1_800_003_600,
            ),
        ],
        failed=[],
        duration_ms=12,
    )


def _partial_failure_result(app_id: str) -> BulkAuthorizeResult:
    base = _all_success_result(app_id)
    return BulkAuthorizeResult(
        total_rows=3,
        succeeded=base.succeeded,
        failed=[
            BulkRowFailure(
                scope_type=OfflineLoginBindingScope.TRIGGER,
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


# ─────── 200 路径 ───────


class TestBulkAuthorizeSuccess:
    def test_items_payload_mapped_and_result_serialized(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, tenant_id, account = _wire(monkeypatch)
        app_id = str(uuid4())
        captured: dict = {}
        _stub_bulk_authorize(monkeypatch, captured, result=_all_success_result(app_id))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize",
            method="POST",
            json=_two_items_body(app_id),
            headers={"Cookie": "thor=s3cr3t"},
        ):
            body, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert status == 200
        assert body["summary"] == {"total_rows": 2, "succeeded": 2, "failed": 0, "duration_ms": 12}
        row = body["succeeded"][0]
        assert row == {
            "scope_type": "service_api",
            "scope_id": app_id,
            "tool_id": "tool-1",
            "tool_title": "Tool One",
            "registered_domain": "alpha.io",
            "binding_id": "bind-1",
            "effective_expires_at": 1_800_000_000,
        }
        # 透传: app/tenant/account/cookies(全量 dict 原样)/session
        assert captured["tenant_id"] == tenant_id
        assert captured["account"] is account
        assert captured["cookies"] == {"thor": "s3cr3t"}
        assert captured["session"] is spy
        # items 转换: Pydantic 字面量 → BulkAuthorizeItem (枚举化 + custom_days 缺省 None)
        items = captured["items"]
        assert len(items) == 2
        first, second = items
        assert first.scope_type is OfflineLoginBindingScope.SERVICE_API
        assert first.scope_id == app_id
        assert first.declaration_type == "forward"
        assert first.user_expires_policy is UserExpiresPolicy.FOLLOW_COOKIE
        assert first.custom_days is None  # JSON 省略 → default None
        assert second.scope_type is OfflineLoginBindingScope.TRIGGER
        assert second.scope_id == "trg-1"
        assert second.declaration_type == "exchange"
        assert second.user_expires_policy is UserExpiresPolicy.CUSTOM_DAYS
        assert second.custom_days == 45
        assert spy.commits == 1
        assert spy.rollbacks == 0
        assert spy.closes == 1

    def test_empty_items_passes_through(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        captured: dict = {}
        _stub_bulk_authorize(
            monkeypatch,
            captured,
            result=BulkAuthorizeResult(total_rows=0, succeeded=[], failed=[], duration_ms=0),
        )

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize", method="POST", json={"items": []}
        ):
            body, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert status == 200
        assert body["summary"] == {"total_rows": 0, "succeeded": 0, "failed": 0, "duration_ms": 0}
        assert captured["items"] == []
        assert spy.commits == 1

    def test_partial_failure_aggregated_in_200(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_bulk_authorize(monkeypatch, {}, result=_partial_failure_result(app_id))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        body_json = {"items": []}  # 行失败与 items 内容正交, 本用例只看 200 聚合形状
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize", method="POST", json=body_json
        ):
            body, status = unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))

        assert status == 200
        assert body["summary"]["succeeded"] == 2
        assert body["summary"]["failed"] == 1
        failed = body["failed"][0]
        assert failed == {
            "scope_type": "trigger",
            "scope_id": "trg-2",
            "tool_id": "tool-3",
            "tool_title": "Tool Three",
            "registered_domain": "gamma.io",
            "reason_code": "missing_cookie",
            "message": "cookie ghost not in request",
        }
        assert "binding_id" not in failed  # 失败行无 binding 字段
        assert spy.commits == 1  # 部分失败仍整体提交成功行


# ─────── payload 边界 (Pydantic → ValueError → 400 invalid_param) ───────


class TestBulkAuthorizePayload:
    @pytest.mark.parametrize(
        "json_body",
        [
            {},  # 缺 items (v1 空 body 形态不再接受)
            {"items": "not-a-list"},
            {
                "items": [
                    {
                        "scope_type": "app",
                        "scope_id": "x",
                        "tool_id": "t",
                        "registered_domain": "a.io",
                        "declaration_type": "forward",
                        "user_expires_policy": "follow_cookie",
                    }
                ]
            },  # scope 'app' 字面量拒绝
            {
                "items": [
                    {
                        "scope_type": "service_api",
                        "scope_id": "x",
                        "tool_id": "t",
                        "registered_domain": "a.io",
                        "declaration_type": "forward",
                        "user_expires_policy": "custom_days",
                        "custom_days": 0,
                    }
                ]
            },  # 越界
            {
                "items": [
                    {
                        "scope_type": "service_api",
                        "scope_id": "x",
                        "tool_id": "t",
                        "registered_domain": "a.io",
                        "declaration_type": "forward",
                        "user_expires_policy": "follow_cookie",
                        "wrapped_capture": "nope",
                    }
                ]
            },  # 未知字段 extra=forbid
            {"items": [], "default_expires_policy": "follow_cookie"},  # 顶层旧字段 extra=forbid
        ],
    )
    def test_invalid_payload_raises_validation_error(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch, json_body: dict
    ) -> None:
        _wire(monkeypatch)
        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with app.test_request_context("/apps/x/offline-login-bindings/bulk-authorize", method="POST", json=json_body):
            with pytest.raises(ValidationError):  # ValidationError ⊆ ValueError → HTTP 层 400 invalid_param
                unwrap(api.post)(api, app_model=SimpleNamespace(id=str(uuid4())))


# ─────── service 错误翻译 (rollback + 专属 HTTP code) ───────


class TestBulkAuthorizeErrors:
    def test_invalid_policy_error_translates_400_and_rolls_back(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_bulk_authorize(monkeypatch, {}, raises=BulkConfigInvalidPolicyError("policy mismatch"))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with pytest.raises(InvalidPolicy) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize",
                method="POST",
                json=_two_items_body(app_id),
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))
        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_policy"
        assert exc_info.value.data and exc_info.value.data["message"] == "policy mismatch"
        assert spy.rollbacks == 1
        assert spy.commits == 0
        assert spy.closes == 1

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
        _stub_bulk_authorize(monkeypatch, {}, raises=error)

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with pytest.raises(InvalidParam) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize",
                method="POST",
                json=_two_items_body(app_id),
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))
        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "invalid_param"
        assert spy.rollbacks == 1
        assert spy.commits == 0
        assert spy.closes == 1

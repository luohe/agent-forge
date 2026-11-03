"""OfflineLoginBindingBulkAuthorizeApi 单测 (app-bulk-login-binding 后端 TRD §7 / 契约 §4.2)。

覆盖 (TRD §8 controller 矩阵):
- POST 200: service 聚合结果原样序列化 (summary + succeeded[] + failed[],
  ``scope_type`` 为枚举字面量, ``effective_expires_at`` 为 epoch int),
  ``session.commit`` 恰好一次且无 rollback;
- 透传: ``app_model`` / ``tenant_id`` / ``account`` / ``request.cookies`` 全量 dict
  原样进入 ``OfflineLoginBindingService.bulk_authorize``;
- ``BulkConfigMissingError`` → 404 ``BulkConfigMissing`` 且 rollback 一次、commit 零次;
- ``BulkDisabledError`` → 400 ``BulkDisabled`` 且 rollback 一次、commit 零次。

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

from controllers.console.app import offline_login_bindings as bulk_module
from controllers.console.app.login_binding_bulk_config import BulkConfigMissing, BulkDisabled
from models.offline_login_binding import OfflineLoginBindingScope
from services.offline_login_binding.bulk_config_service import BulkConfigMissingError, BulkDisabledError
from services.offline_login_binding.service import (
    BulkAuthorizeResult,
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
    def test_all_success_serializes_and_commits_once(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, tenant_id, account = _wire(monkeypatch)
        app_id = str(uuid4())
        captured: dict = {}
        _stub_bulk_authorize(monkeypatch, captured, result=_all_success_result(app_id))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with app.test_request_context(
            f"/apps/{app_id}/offline-login-bindings/bulk-authorize",
            method="POST",
            json={},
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
        assert spy.commits == 1
        assert spy.rollbacks == 0
        assert spy.closes == 1

    def test_partial_failure_aggregated_in_200(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_bulk_authorize(monkeypatch, {}, result=_partial_failure_result(app_id))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with app.test_request_context(f"/apps/{app_id}/offline-login-bindings/bulk-authorize", method="POST", json={}):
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


# ─────── 整体失败翻译 ───────


class TestBulkAuthorizeErrors:
    def test_missing_config_translates_404_and_rolls_back(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_bulk_authorize(monkeypatch, {}, raises=BulkConfigMissingError("no config"))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with pytest.raises(BulkConfigMissing) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize", method="POST", json={}
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))
        assert exc_info.value.code == 404
        assert exc_info.value.error_code == "bulk_config_missing"
        assert spy.rollbacks == 1
        assert spy.commits == 0
        assert spy.closes == 1

    def test_disabled_config_translates_400_and_rolls_back(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        spy, _, _ = _wire(monkeypatch)
        app_id = str(uuid4())
        _stub_bulk_authorize(monkeypatch, {}, raises=BulkDisabledError("disabled"))

        api = bulk_module.OfflineLoginBindingBulkAuthorizeApi()
        with pytest.raises(BulkDisabled) as exc_info:
            with app.test_request_context(
                f"/apps/{app_id}/offline-login-bindings/bulk-authorize", method="POST", json={}
            ):
                unwrap(api.post)(api, app_model=SimpleNamespace(id=app_id))
        assert exc_info.value.code == 400
        assert exc_info.value.error_code == "bulk_disabled"
        assert spy.rollbacks == 1
        assert spy.commits == 0

"""service_api/app/offline_login_bindings 单测 (path 凭证 + scope slug 单端点)。

覆盖:
- ``_validate_olb_key_by_id``: id 不存在或类型非 olb → ``Unauthorized``;
  命中则直通并 ``record_token_usage``。
- ``_load_app``: ``api_token.app_id`` 反查 App;不存在 → Unauthorized。
- ``_load_key_owner``: ``created_by IS NULL`` / Account 被删 → ``ForbiddenOperator``
  (403, 决策 11);正常路径返回 Account。
- ``_check_rate_limit``: 60 次/分/App 滑窗 (决策 10);触顶 → 429 + Retry-After: 60。
- ``_serialize_remote_bulk_result``: 形状与契约 §4.2 一致 (scope/tool/domain
  四元组 + binding_id / reason_code 分行)。
- ``TestEndpointScopeDispatch``: 单端点 ``/<uuid:api_token_id>/<scope_slug>``,
  ``service-api`` / ``triggers`` slug 各自映射到正确的 ``scope_type`` 调共享
  handler;未知 slug → 400 invalid_param。
- ``test_http_error_classes_render_contract_codes``: 真实 ExternalApi 进程内渲染,
  锁定**类名 snake_case == wire code** 约定;v3 的 ``bulk_selection_not_found``
  与 ``forbidden_token_type`` 已随 selections / Bearer 链路下线,不得复活。

POST 主流程编排被 console 端 ``test_bulk_authorize.py`` 已覆盖
(``OfflineLoginBindingService.bulk_authorize`` 的 HappyPath),这里只对
controller 边界逻辑做单点验证,不再走大套件的 SQLite eligibility 场景。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from flask import Blueprint, Flask
from flask_restx import Resource
from sqlalchemy.orm import Session
from werkzeug.exceptions import Unauthorized

from controllers.service_api.app import offline_login_bindings as olb_module
from controllers.service_api.app.error import (
    ForbiddenOperator,
    InvalidParam,
    RateLimitExceeded,
)
from controllers.service_api.app.offline_login_bindings import (
    _check_rate_limit,
    _load_app,
    _load_key_owner,
    _request_cookies_dict,
    _serialize_remote_bulk_result,
    _validate_olb_key_by_id,
)
from libs.external_api import ExternalApi
from models.account import Account, AccountStatus
from models.enums import ApiTokenType
from models.model import ApiToken, App
from models.offline_login_binding import OfflineLoginBindingScope
from services.offline_login_binding.service import BulkAuthorizeResult, BulkRowFailure, BulkRowSuccess

# ─────── 工具 ───────


def _tenant_id() -> str:
    return str(uuid4())


def _insert_app(sqlite_session: Session, *, tenant_id: str) -> App:
    app_model = App(
        tenant_id=tenant_id,
        name=f"app-{uuid4().hex[:6]}",
        mode="agent-chat",
        icon="",
        enable_site=False,
        enable_api=True,
        max_active_requests=None,
    )
    sqlite_session.add(app_model)
    sqlite_session.flush()
    return app_model


def _insert_olb_token(sqlite_session: Session, *, tenant_id: str, app_id: str, created_by: str | None) -> ApiToken:
    token = ApiToken()
    token.app_id = app_id
    token.tenant_id = tenant_id
    token.token = f"olb-{uuid4().hex[:24]}"
    token.type = ApiTokenType.OFFLINE_LOGIN_BINDING
    token.name = "key-1"
    token.created_by = created_by
    sqlite_session.add(token)
    sqlite_session.flush()
    return token


def _insert_app_token(sqlite_session: Session, *, tenant_id: str, app_id: str) -> ApiToken:
    token = ApiToken()
    token.app_id = app_id
    token.tenant_id = tenant_id
    token.token = f"app-{uuid4().hex[:24]}"
    token.type = ApiTokenType.APP
    sqlite_session.add(token)
    sqlite_session.flush()
    return token


def _insert_account(sqlite_session: Session) -> Account:
    account = Account(
        email=f"{uuid4().hex[:8]}@example.com",
        name=f"acc-{uuid4().hex[:6]}",
        status=AccountStatus.ACTIVE,
    )
    sqlite_session.add(account)
    sqlite_session.flush()
    return account


# ─────── _validate_olb_key_by_id ───────


class TestValidateOlbKeyById:
    def test_unknown_id_raises_unauthorized(self, sqlite_session: Session) -> None:
        with pytest.raises(Unauthorized):
            _validate_olb_key_by_id(api_token_id=uuid4(), session=sqlite_session)

    def test_non_olb_type_id_rejected(
        self, sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        api_token = _insert_app_token(sqlite_session, tenant_id=tenant_id, app_id=app_model.id)
        sqlite_session.commit()

        # record_token_usage 不应被触达 — 类型错就直接 401
        recorded: list[tuple[str, str]] = []
        monkeypatch.setattr(olb_module, "record_token_usage", lambda t, s: recorded.append((t, s)))

        with pytest.raises(Unauthorized):
            _validate_olb_key_by_id(api_token_id=UUID(api_token.id), session=sqlite_session)
        assert recorded == []

    def test_olb_id_passes_and_records_usage(
        self, sqlite_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        owner = _insert_account(sqlite_session)
        api_token = _insert_olb_token(sqlite_session, tenant_id=tenant_id, app_id=app_model.id, created_by=owner.id)
        sqlite_session.commit()

        recorded: list[tuple[str, str]] = []
        monkeypatch.setattr(olb_module, "record_token_usage", lambda t, s: recorded.append((t, s)))

        result = _validate_olb_key_by_id(api_token_id=UUID(api_token.id), session=sqlite_session)

        assert result.id == api_token.id
        assert recorded == [(api_token.token, "offline_login_binding")]


# ─────── _load_app / _load_key_owner ───────


class TestLoadAppAndOwner:
    def test_load_app_returns_app(self, sqlite_session: Session) -> None:
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        owner = _insert_account(sqlite_session)
        api_token = _insert_olb_token(sqlite_session, tenant_id=tenant_id, app_id=app_model.id, created_by=owner.id)
        sqlite_session.commit()
        assert _load_app(api_token=api_token, session=sqlite_session).id == app_model.id

    def test_load_app_missing_raises_unauthorized(self, sqlite_session: Session) -> None:
        """token.app_id 悬空(运维手改/跨租户漂移)→ 401 Unauthorized,防越权。"""
        tenant_id = _tenant_id()
        owner = _insert_account(sqlite_session)
        phantom_app_id = str(uuid4())
        api_token = _insert_olb_token(sqlite_session, tenant_id=tenant_id, app_id=phantom_app_id, created_by=owner.id)
        sqlite_session.commit()
        with pytest.raises(Unauthorized):
            _load_app(api_token=api_token, session=sqlite_session)

    def test_load_key_owner_missing_created_by(self, sqlite_session: Session) -> None:
        """决策 11: ``created_by IS NULL`` → 403 forbidden_operator。"""
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        api_token = _insert_olb_token(sqlite_session, tenant_id=tenant_id, app_id=app_model.id, created_by=None)
        sqlite_session.commit()
        with pytest.raises(ForbiddenOperator) as exc_info:
            _load_key_owner(api_token=api_token, session=sqlite_session)
        assert exc_info.value.code == 403
        assert exc_info.value.error_code == "forbidden_operator"

    def test_load_key_owner_dangling_account(self, sqlite_session: Session) -> None:
        """决策 11: owner Account 被删 → 403 forbidden_operator。"""
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        ghost_owner_id = str(uuid4())  # 未落库
        api_token = _insert_olb_token(
            sqlite_session, tenant_id=tenant_id, app_id=app_model.id, created_by=ghost_owner_id
        )
        sqlite_session.commit()
        with pytest.raises(ForbiddenOperator):
            _load_key_owner(api_token=api_token, session=sqlite_session)

    def test_load_key_owner_returns_account(self, sqlite_session: Session) -> None:
        tenant_id = _tenant_id()
        app_model = _insert_app(sqlite_session, tenant_id=tenant_id)
        owner = _insert_account(sqlite_session)
        api_token = _insert_olb_token(sqlite_session, tenant_id=tenant_id, app_id=app_model.id, created_by=owner.id)
        sqlite_session.commit()
        assert _load_key_owner(api_token=api_token, session=sqlite_session).id == owner.id


# ─────── _check_rate_limit(决策 10)───────


class _FakePipeline:
    """最小 Redis pipeline 替代物,预设 zcard 返回值。"""

    def __init__(self, count: int) -> None:
        self._count = count
        self.calls: list[tuple] = []

    def zremrangebyscore(self, *args: Any) -> _FakePipeline:
        self.calls.append(("zremrangebyscore", args))
        return self

    def zcard(self, *args: Any) -> _FakePipeline:
        self.calls.append(("zcard", args))
        return self

    def zadd(self, *args: Any) -> _FakePipeline:
        self.calls.append(("zadd", args))
        return self

    def expire(self, *args: Any) -> _FakePipeline:
        self.calls.append(("expire", args))
        return self

    def execute(self) -> list[Any]:
        return [0, self._count, True, True]


class TestCheckRateLimit:
    def test_under_limit_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _FakePipeline(count=59)
        fake_redis = SimpleNamespace(pipeline=lambda: fake)
        monkeypatch.setattr(olb_module, "redis_client", fake_redis)
        _check_rate_limit(app_id=str(uuid4()))  # 不抛即通过

    def test_at_limit_raises_with_retry_after(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from werkzeug.exceptions import HTTPException

        fake = _FakePipeline(count=60)
        fake_redis = SimpleNamespace(pipeline=lambda: fake)
        monkeypatch.setattr(olb_module, "redis_client", fake_redis)
        with pytest.raises(RateLimitExceeded) as exc_info:
            _check_rate_limit(app_id=str(uuid4()))
        assert isinstance(exc_info.value, HTTPException)
        assert exc_info.value.code == 429
        assert exc_info.value.error_code == "rate_limit_exceeded"
        assert exc_info.value.headers == {"Retry-After": "60"}

    def test_key_shape_uses_app_id(self, monkeypatch: pytest.MonkeyPatch) -> None:
        app_id = str(uuid4())
        fake = _FakePipeline(count=0)
        fake_redis = SimpleNamespace(pipeline=lambda: fake)
        monkeypatch.setattr(olb_module, "redis_client", fake_redis)
        _check_rate_limit(app_id=app_id)
        # 第一个 pipeline 命令(zremrangebyscore)带 key,验证 key 形状
        first_call = fake.calls[0]
        assert first_call[0] == "zremrangebyscore"
        assert first_call[1][0] == f"olb_bulk_rate_limit:{app_id}"


# ─────── _request_cookies_dict / _serialize_remote_bulk_result ───────


class TestCookieAndSerialization:
    def test_cookies_dict_from_request(self, app: Flask) -> None:
        with app.test_request_context("/v1/x", method="POST", headers={"Cookie": "session=abc; user_token=xyz"}):
            cookies = _request_cookies_dict()
        assert cookies == {"session": "abc", "user_token": "xyz"}

    def test_cookies_dict_empty(self, app: Flask) -> None:
        with app.test_request_context("/v1/x", method="POST"):
            cookies = _request_cookies_dict()
        assert cookies == {}

    def test_serialize_succeeded_and_failed(self) -> None:
        result = BulkAuthorizeResult(
            total_rows=2,
            succeeded=[
                BulkRowSuccess(
                    scope_type=OfflineLoginBindingScope.SERVICE_API,
                    scope_id="scope-1",
                    tool_id="tool-a",
                    tool_title="Tool A",
                    registered_domain="a.com",
                    binding_id="binding-1",
                    effective_expires_at=1700000000,
                )
            ],
            failed=[
                BulkRowFailure(
                    scope_type=OfflineLoginBindingScope.SERVICE_API,
                    scope_id="scope-1",
                    tool_id="tool-b",
                    tool_title="Tool B",
                    registered_domain="b.com",
                    reason_code="cookie_missing",
                    message="missing session cookie",
                )
            ],
            duration_ms=42,
        )

        shape = _serialize_remote_bulk_result(result)

        assert shape["summary"] == {"total_rows": 2, "succeeded": 1, "failed": 1, "duration_ms": 42}
        assert shape["succeeded"][0]["binding_id"] == "binding-1"
        assert shape["succeeded"][0]["scope_type"] == "service_api"
        assert shape["failed"][0]["reason_code"] == "cookie_missing"
        assert shape["failed"][0]["tool_id"] == "tool-b"


# ─────── wire envelope: 类名 snake_case == code 锁定 ───────


class TestEndpointScopeDispatch:
    """当前形态: 单端点 ``/<uuid:api_token_id>/<scope_slug>``,slug 段→ scope 映射锁定。"""

    @pytest.mark.parametrize(
        ("slug", "expected_scope"),
        [
            ("service-api", OfflineLoginBindingScope.SERVICE_API),
            ("triggers", OfflineLoginBindingScope.TRIGGER),
        ],
    )
    def test_slug_dispatches_scope(
        self, monkeypatch: pytest.MonkeyPatch, slug: str, expected_scope: OfflineLoginBindingScope
    ) -> None:
        captured: dict = {}
        monkeypatch.setattr(
            olb_module,
            "_run_remote_bulk_authorize",
            lambda *, api_token_id, scope_type: captured.update(
                api_token_id=api_token_id, scope_type=scope_type
            ),
        )
        token_id = uuid4()
        olb_module.OfflineLoginBindingKeyBulkAuthorizeApi().post(api_token_id=token_id, scope_slug=slug)
        assert captured["scope_type"] is expected_scope
        assert captured["api_token_id"] == token_id

    def test_unknown_slug_raises_invalid_param(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _boom(*, api_token_id, scope_type):  # 不应被触达
            raise AssertionError("handler must not run for unknown slug")

        monkeypatch.setattr(olb_module, "_run_remote_bulk_authorize", _boom)
        with pytest.raises(InvalidParam):
            olb_module.OfflineLoginBindingKeyBulkAuthorizeApi().post(api_token_id=uuid4(), scope_slug="bogus")


@pytest.mark.parametrize(
    ("exc_cls", "expected_code", "expected_status"),
    [
        (InvalidParam, "invalid_param", 400),
        (ForbiddenOperator, "forbidden_operator", 403),
        (RateLimitExceeded, "rate_limit_exceeded", 429),
    ],
)
def test_http_error_classes_render_contract_codes(
    exc_cls: type[Exception], expected_code: str, expected_status: int
) -> None:
    """真实 ExternalApi 进程内渲染:wire ``code`` 由**类名 snake_case** 推导,
    重命名类即破坏契约 (决策 1/4/9/10/11 锁定字面量)。"""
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

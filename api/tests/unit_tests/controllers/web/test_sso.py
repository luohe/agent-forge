"""Unit tests for controllers.web.sso — 失败一律 302 回登录页的行为守卫。

整页跳转型接口回裸 JSON 会得到白屏;这里锁定 CR 修复后的契约:
任何拒绝(SSO 未开启/站点未开开关/ticket 缺失/验票失败)都重定向到
webapp-signin 并携带 message。
"""

from __future__ import annotations

import urllib.parse
from types import SimpleNamespace
from typing import Any

import pytest
from flask import Flask

from configs import dify_config
from controllers.web import sso as sso_module
from extensions.ext_database import db as real_db
from libs.jd_sso import SsoServiceError, SsoTicketInvalidError


def _expected_location(message: str) -> str:
    return f"{dify_config.APP_WEB_URL}/webapp-signin?message={urllib.parse.quote(message)}"


class TestRedirectSigninWithMessage:
    def test_builds_302_to_signin_with_quoted_message(self, app: Flask) -> None:
        message = "SSO 登录失败,请重试"
        with app.test_request_context():
            response = sso_module._redirect_signin_with_message(message)

        assert response.status_code == 302
        assert response.location == _expected_location(message)


class TestSsoLoginGet:
    def test_sso_disabled_redirects_to_signin_instead_of_json_400(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: False)

        with app.test_request_context("/sso/login"):
            response = sso_module.SsoLogin().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_UNAVAILABLE_MESSAGE)

    def test_missing_site_redirects_to_signin(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: True)
        monkeypatch.setattr(
            sso_module,
            "db",
            _FakeDB(scalar_result=None),
        )

        with app.test_request_context("/sso/login?app_code=code-1"):
            response = sso_module.SsoLogin().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_UNAVAILABLE_MESSAGE)

    def test_public_site_redirects_to_signin(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        """SSO 可用性由访问模式直接决定(决策 8):public 站点匿名可达、无需登录,拒绝。"""
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: True)

        public_site = SimpleNamespace(access_mode="public")
        monkeypatch.setattr(sso_module, "db", _FakeDB(scalar_result=public_site))

        with app.test_request_context("/sso/login?app_code=code-1"):
            response = sso_module.SsoLogin().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_UNAVAILABLE_MESSAGE)

    def test_protected_site_proceeds_to_ssa_redirect(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: True)
        monkeypatch.setattr(dify_config, "JD_SSO_LOGIN_URL", "https://ssa.example.com/login")

        protected_site = SimpleNamespace(access_mode="private")
        monkeypatch.setattr(sso_module, "db", _FakeDB(scalar_result=protected_site))

        with app.test_request_context("/sso/login?app_code=code-1"):
            response = sso_module.SsoLogin().get()

        assert response.status_code == 302
        assert response.location.startswith("https://ssa.example.com/login?ReturnUrl=")


class _FakeDB:
    """Min db stub: session.scalar 返回给定结果;只覆盖 SSO 登录的站点查询路径。"""

    select = staticmethod(real_db.select)

    def __init__(self, scalar_result: Any) -> None:
        self.session = self._Session(scalar_result)

    class _Session:
        def __init__(self, scalar_result: Any) -> None:
            self._scalar_result = scalar_result

        def scalar(self, *_args: Any, **_kwargs: Any) -> Any:
            return self._scalar_result


class TestSsoCallbackGet:
    def _patch_common(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: True)
        monkeypatch.setattr(sso_module, "decode_oauth_state", lambda _state: {"redirect_url": None})

    def test_sso_disabled_redirects_to_signin(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sso_module, "_sso_is_usable", lambda: False)

        with app.test_request_context("/sso/callback"):
            response = sso_module.SsoCallback().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_UNAVAILABLE_MESSAGE)

    def test_missing_ticket_redirects_with_failure_message(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        self._patch_common(monkeypatch)

        with app.test_request_context("/sso/callback"):
            response = sso_module.SsoCallback().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_FAILURE_MESSAGE)

    def test_invalid_ticket_redirects_with_failure_message(self, app: Flask, monkeypatch: pytest.MonkeyPatch) -> None:
        self._patch_common(monkeypatch)
        monkeypatch.setattr(sso_module, "exchange_service_ticket", lambda *_a, **_k: "ticket-1")

        def reject(*_args: Any, **_kwargs: Any) -> Any:
            raise SsoTicketInvalidError("bad ticket")

        monkeypatch.setattr(sso_module, "verify_ticket", reject)

        with app.test_request_context("/sso/callback?sso_service_ticket=st-1"):
            response = sso_module.SsoCallback().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_FAILURE_MESSAGE)

    def test_sso_service_error_redirects_with_service_down_message(
        self, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._patch_common(monkeypatch)
        monkeypatch.setattr(sso_module, "exchange_service_ticket", lambda *_a, **_k: "ticket-1")

        def raise_service_error(*_args: Any, **_kwargs: Any) -> Any:
            raise SsoServiceError("down")

        monkeypatch.setattr(sso_module, "verify_ticket", raise_service_error)

        with app.test_request_context("/sso/callback?sso_service_ticket=st-1"):
            response = sso_module.SsoCallback().get()

        assert response.status_code == 302
        assert response.location == _expected_location(sso_module._SSO_SERVICE_DOWN_MESSAGE)

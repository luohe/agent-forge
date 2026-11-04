"""Unit tests for ``controllers/console/auth/sso.py``.

Two GET endpoints:
- ``/console/api/sso/login``     — 302 to the ssa login page.
- ``/console/api/sso/callback``  — verifyTicket → _generate_account → 302 to console.

Gating (decision D-7): both endpoints return 400 when JD_SSO is disabled OR
when it's half-configured (KEY/TOKEN/APP_URL any missing). State is opaque to
us — invite_token/timezone/language/redirect_url round-trip via
``encode_oauth_state`` / ``decode_oauth_state`` unchanged.
"""

import base64
import json
import urllib.parse
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_restx import Api

from controllers.console.auth.sso import SsoCallback, SsoLogin
from libs.jd_sso import JdSsoUserInfo, SsoServiceError, SsoTicketInvalidError


@pytest.fixture
def sso_config():
    """Patch dify_config into a JD-SSO-enabled, fully-credentialed state."""
    with patch("controllers.console.auth.sso.dify_config") as m:
        m.JD_SSO_ENABLED = True
        m.JD_SSO_KEY = "test3"
        m.JD_SSO_TOKEN = "347c6161e79f4b6a8873202dd5fe7e8f"
        m.JD_SSO_APP_URL = "https://ssa.jdtest.net/"
        m.JD_SSO_COOKIE_NAME = "sso.jd.com"
        m.JD_SSO_LOGIN_URL = "https://ssa.jdtest.net/sso/login"
        m.CONSOLE_API_URL = "https://agent-forge.jdtest.net"
        m.CONSOLE_WEB_URL = "https://agent-forge.jdtest.net"
        yield m


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["TESTING"] = True
    return app


@pytest.fixture
def api(app: Flask):
    return Api(app)


@pytest.fixture
def client(app: Flask, api: Api):
    api.add_resource(SsoLogin, "/sso/login")
    api.add_resource(SsoCallback, "/sso/callback")
    return app.test_client()


def _encode_state(**kwargs) -> str:
    from libs.oauth import encode_oauth_state

    return encode_oauth_state(**kwargs) or ""


def _base64_json(state: str) -> dict:
    """Decode ``libs.oauth.encode_oauth_state``-style payload (base64url padded-less)."""
    padded = state + "=" * (-len(state) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))


class TestSsoLogin:
    def test_disabled_returns_400(self, app: Flask):
        # Explicitly force JD SSO off — do not rely on the ambient dev .env
        # (which now carries JD_SSO_ENABLED=true / KEY / TOKEN / APP_URL for e2e).
        with patch("controllers.console.auth.sso.dify_config") as cfg:
            cfg.JD_SSO_ENABLED = False
            with app.test_request_context("/sso/login", method="GET"):
                response = SsoLogin().get()
        body, status = response
        assert status == 400
        assert body == {"error": "SSO login is not enabled"}

    def test_partial_config_returns_400(self, app: Flask, sso_config):
        sso_config.JD_SSO_TOKEN = ""  # KEY+APP_URL set, TOKEN missing
        with app.test_request_context("/sso/login", method="GET"):
            response = SsoLogin().get()
        body, status = response
        assert status == 400
        assert body == {"error": "SSO login is not enabled"}

    def test_redirects_to_ssa_with_embedded_returnurl(self, app: Flask, sso_config):
        with app.test_request_context("/sso/login", method="GET"):
            response = SsoLogin().get()
        # flask.redirect returns a Response; we assert on Location header.
        assert response.status_code == 302
        location = response.headers["Location"]

        # Outer URL is the ssa login endpoint with ReturnUrl query param
        assert location.startswith("https://ssa.jdtest.net/sso/login?ReturnUrl=")

        # Inner ReturnUrl decodes to dify's /sso/callback
        parsed = urllib.parse.urlsplit(location)
        outer_qs = urllib.parse.parse_qs(parsed.query)
        return_url_enc = outer_qs["ReturnUrl"][0]
        return_url = urllib.parse.unquote(return_url_enc)
        assert return_url.startswith("https://agent-forge.jdtest.net/console/api/sso/callback")

    def test_state_carries_invite_token_and_locale(self, app: Flask, sso_config):
        with app.test_request_context(
            "/sso/login?invite_token=inv-abc&timezone=Asia/Shanghai&language=zh-Hans",
            method="GET",
        ):
            response = SsoLogin().get()

        location = response.headers["Location"]
        parsed = urllib.parse.urlsplit(location)
        return_url = urllib.parse.unquote(urllib.parse.parse_qs(parsed.query)["ReturnUrl"][0])
        callback_parsed = urllib.parse.urlsplit(return_url)
        callback_qs = urllib.parse.parse_qs(callback_parsed.query)
        state = callback_qs["state"][0]

        decoded = _base64_json(state)
        assert decoded["invite_token"] == "inv-abc"
        assert decoded["timezone"] == "Asia/Shanghai"
        assert decoded["language"] == "zh-Hans"

    def test_omits_state_query_when_nothing_to_carry(self, app: Flask, sso_config):
        with app.test_request_context("/sso/login", method="GET"):
            response = SsoLogin().get()
        location = response.headers["Location"]
        return_url = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["ReturnUrl"][0])
        # No state → clean callback URL without '?' trailing
        assert "?state=" not in return_url


class TestSsoCallback:
    def test_disabled_returns_400(self, app: Flask):
        with patch("controllers.console.auth.sso.dify_config") as cfg:
            cfg.JD_SSO_ENABLED = False
            with app.test_request_context("/sso/callback", method="GET"):
                response = SsoCallback().get()
        body, status = response
        assert status == 400
        assert body == {"error": "SSO login is not enabled"}

    def test_missing_cookie_redirects_to_signin_with_message(self, app: Flask, sso_config):
        with app.test_request_context("/sso/callback", method="GET"):
            response = SsoCallback().get()
        assert response.status_code == 302
        location = response.headers["Location"]
        assert location.startswith("https://agent-forge.jdtest.net/signin?message=")
        # URL-encoded Chinese message
        msg = urllib.parse.unquote(urllib.parse.urlsplit(location).query.split("=", 1)[1])
        assert msg == "SSO 登录失败,请重试"

    @patch("controllers.console.auth.sso._redirect_with_console_session")
    @patch("controllers.console.auth.sso._generate_account")
    @patch("controllers.console.auth.sso.TenantService.create_owner_tenant_if_not_exist")
    @patch("controllers.console.auth.sso.verify_ticket")
    @patch("controllers.console.auth.sso.exchange_service_ticket")
    def test_query_param_service_ticket_exchanged_before_verify(
        self,
        mock_exchange: MagicMock,
        mock_verify: MagicMock,
        mock_tenant: MagicMock,
        mock_generate: MagicMock,
        mock_redirect: MagicMock,
        app: Flask,
        sso_config,
    ):
        """Cross-domain path: ssa.jdtest.net回跳时浏览器无法带 .jdtest.net cookie,
        ssa 改把一次性 service ticket 放在 `sso_service_ticket` query param。
        sso.py 必须先 getTicket 换正式 ticket 再 verifyTicket(直接验 ST 会被 ssa
        以 REQ_CODE=3 拒),并把换回的正式 ticket 写成 host-only cookie 供 refresh
        guard 复用。
        """
        mock_exchange.return_value = "FORMAL-TICKET"
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")
        new_account = MagicMock()
        new_account.status = "active"
        mock_generate.return_value = (new_account, True)
        mock_redirect.return_value = MagicMock(status_code=302)

        # 无 cookie —— 只有 query param
        with app.test_request_context(
            "/sso/callback?sso_service_ticket=BJ.QUERY-PATH",
            method="GET",
        ):
            SsoCallback().get()

        # 换票:getTicket 拿到的是 query 里的 service ticket
        mock_exchange.assert_called_once()
        assert mock_exchange.call_args.args[0] == "BJ.QUERY-PATH"
        # 验票:verifyTicket 收到的是换回的正式 ticket,不是 service ticket
        mock_verify.assert_called_once()
        assert mock_verify.call_args.args[0] == "FORMAL-TICKET"
        # _generate_account 也必须被调用 —— 跨域场景下同一条完整登录链路
        mock_generate.assert_called_once()
        # 换票成功后写 host-only cookie,供决策-1 refresh guard 复用。
        # 注意:必须用 jd_sso_exchanged_ticket 而非官方 sso.jd.com 名——
        # 跨域浏览器可能持有其它域级的同名遗留票,重名会让 guard 取值不确定。
        set_cookie = mock_redirect.return_value.set_cookie
        set_cookie.assert_called_once()
        assert set_cookie.call_args.args[:2] == ("jd_sso_exchanged_ticket", "FORMAL-TICKET")

    @patch("controllers.console.auth.sso._redirect_with_console_session")
    @patch("controllers.console.auth.sso._generate_account")
    @patch("controllers.console.auth.sso.TenantService.create_owner_tenant_if_not_exist")
    @patch("controllers.console.auth.sso.verify_ticket")
    @patch("controllers.console.auth.sso.exchange_service_ticket")
    def test_query_param_wins_over_cookie_when_both_present(
        self,
        mock_exchange: MagicMock,
        mock_verify: MagicMock,
        mock_tenant: MagicMock,
        mock_generate: MagicMock,
        mock_redirect: MagicMock,
        app: Flask,
        sso_config,
    ):
        """Defensive: cookie 可能是过时遗留(.jd.com 长 TTL 域),
        而 ssa 这次显式放进 query 的 ticket 才是当下官方认可的入场券,
        必须 query 优先于 cookie。"""
        mock_exchange.return_value = "FORMAL-WINS"
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")
        new_account = MagicMock()
        new_account.status = "active"
        mock_generate.return_value = (new_account, True)
        mock_redirect.return_value = MagicMock(status_code=302)

        with app.test_request_context(
            "/sso/callback?sso_service_ticket=BJ.QUERY-WINS",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.COOKIE-SHOULD-BE-IGNORED"},
        ):
            SsoCallback().get()

        assert mock_exchange.call_args.args[0] == "BJ.QUERY-WINS"
        assert mock_verify.call_args.args[0] == "FORMAL-WINS"

    @patch("controllers.console.auth.sso.verify_ticket")
    def test_invalid_ticket_redirects_with_failure_message(self, mock_verify: MagicMock, app: Flask, sso_config):
        mock_verify.side_effect = SsoTicketInvalidError("ssa rejected")
        with app.test_request_context(
            "/sso/callback",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.FORGED"},
        ):
            response = SsoCallback().get()
        assert response.status_code == 302
        location = response.headers["Location"]
        msg = urllib.parse.unquote(urllib.parse.urlsplit(location).query.split("=", 1)[1])
        assert msg == "SSO 登录失败,请重试"

    @patch("controllers.console.auth.sso.verify_ticket")
    def test_service_error_redirects_with_retry_banner(self, mock_verify: MagicMock, app: Flask, sso_config):
        mock_verify.side_effect = SsoServiceError("ssa unreachable")
        with app.test_request_context(
            "/sso/callback",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.ANY"},
        ):
            response = SsoCallback().get()
        assert response.status_code == 302
        msg = urllib.parse.unquote(urllib.parse.urlsplit(response.headers["Location"]).query.split("=", 1)[1])
        assert msg == "SSO 登录服务暂不可用,请稍后重试"

    @patch("controllers.console.auth.sso._redirect_with_console_session")
    @patch("controllers.console.auth.sso._generate_account")
    @patch("controllers.console.auth.sso.TenantService.create_owner_tenant_if_not_exist")
    @patch("controllers.console.auth.sso.verify_ticket")
    def test_valid_ticket_new_user_flows_through_shared_pipeline(
        self,
        mock_verify: MagicMock,
        mock_tenant: MagicMock,
        mock_generate: MagicMock,
        mock_redirect: MagicMock,
        app: Flask,
        sso_config,
    ):
        """New user: verify → translate → _generate_account → 302 with cookies.

        We don't exercise the shared pipeline itself (oauth.py tests own that
        contract); we assert the glue calls match exactly what OAuth callback
        would do for the same payload.
        """
        mock_verify.return_value = JdSsoUserInfo(
            username="BJCHYA",  # mixed case — must be lowercased by to_oauth_user_info
            email="bjchya@jd.com",
            fullname="张三",
        )
        new_account = MagicMock()
        new_account.status = "active"
        mock_generate.return_value = (new_account, True)
        mock_redirect.return_value = MagicMock(status_code=302, headers={"Location": "https://agent-forge/"})

        with app.test_request_context(
            "/sso/callback",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.VALID"},
        ):
            SsoCallback().get()

        # Pipeline call: provider + OAuthUserInfo with lowercased id
        mock_generate.assert_called_once()
        args = mock_generate.call_args.args
        assert args[0] == "jd_sso"
        user_info = args[1]
        assert user_info.id == "bjchya"
        assert user_info.email == "bjchya@jd.com"
        assert user_info.name == "张三"

    @patch("controllers.console.auth.sso._redirect_with_console_session")
    @patch("controllers.console.auth.sso._generate_account")
    @patch("controllers.console.auth.sso.TenantService.create_owner_tenant_if_not_exist")
    @patch("controllers.console.auth.sso.verify_ticket")
    def test_relative_redirect_url_anchored_on_web_origin(
        self,
        mock_verify: MagicMock,
        mock_tenant: MagicMock,
        mock_generate: MagicMock,
        mock_redirect: MagicMock,
        app: Flask,
        sso_config,
    ):
        """A relative ``redirect_url`` must resume on the console web app, not the API.

        The callback handler runs on CONSOLE_API_URL; a bare relative Location
        (e.g. ``/agents/<id>/access`` carried over from /signin) would be
        resolved by the browser against the API origin (local :5001).
        """
        sso_config.CONSOLE_API_URL = "https://api.example.com:5001"
        sso_config.CONSOLE_WEB_URL = "https://console.example.com:3000"
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")
        account = MagicMock()
        account.status = "active"
        mock_generate.return_value = (account, False)
        mock_redirect.return_value = MagicMock(status_code=302)

        state = _encode_state(redirect_url="/agents/app-1/access")
        qs = urllib.parse.urlencode({"state": state})
        with app.test_request_context(
            f"/sso/callback?{qs}",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.VALID"},
        ):
            SsoCallback().get()

        target_url = mock_redirect.call_args.args[1]
        assert target_url == "https://console.example.com:3000/agents/app-1/access?oauth_new_user=false"

    @patch("controllers.console.auth.sso._redirect_with_console_session")
    @patch("controllers.console.auth.sso.AccountService.link_account_integrate")
    @patch("controllers.console.auth.sso.RegisterService.is_valid_invite_token")
    @patch("controllers.console.auth.sso.RegisterService.get_invitation_if_token_valid")
    @patch("controllers.console.auth.sso.verify_ticket")
    def test_invite_branch_links_account_to_invited_tenant(
        self,
        mock_verify: MagicMock,
        mock_get_invite: MagicMock,
        mock_valid_invite: MagicMock,
        mock_link: MagicMock,
        mock_redirect: MagicMock,
        app: Flask,
        sso_config,
    ):
        """Invite + SSO: bind to the invited account, redirect to invite-settings."""
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")
        mock_valid_invite.return_value = True
        invited_account = MagicMock()
        invited_account.status = "active"
        mock_get_invite.return_value = {
            "data": {"email": "zhangsan@jd.com"},
            "account": invited_account,
        }
        mock_redirect.return_value = MagicMock(status_code=302)

        state = _encode_state(invite_token="inv-real-123")
        qs = urllib.parse.urlencode({"state": state})
        with app.test_request_context(
            f"/sso/callback?{qs}",
            method="GET",
            headers={"Cookie": "sso.jd.com=BJ.VALID"},
        ):
            SsoCallback().get()

        mock_link.assert_called_once()
        args = mock_link.call_args.args
        assert args[0] == "jd_sso"
        assert args[1] == "zhangsan"

    @patch("controllers.console.auth.sso.verify_ticket")
    def test_ticket_never_echoed_in_response(self, mock_verify: MagicMock, app: Flask, sso_config):
        """B5.6: hardening invariant — ticket must not leak into body, redirect URL, or headers."""
        mock_verify.side_effect = SsoTicketInvalidError("ssa rejected")
        ticket = "BJ.SECRET-DO-NOT-ECHO"
        with app.test_request_context(
            "/sso/callback",
            method="GET",
            headers={"Cookie": f"sso.jd.com={ticket}"},
        ):
            response = SsoCallback().get()
        # Check redirect target
        assert ticket not in str(response.headers.get("Location", ""))
        # Check response body (redirect usually has small HTML body, but we
        # assert strictly anyway)
        body = response.get_data(as_text=True)
        assert ticket not in body


class TestSsoBothEndpointsRejectHalfConfig:
    """AC-4: every half-config combo must produce 400 on both endpoints."""

    @pytest.mark.parametrize("missing", ["JD_SSO_KEY", "JD_SSO_TOKEN", "JD_SSO_APP_URL"])
    def test_login_400_when_field_missing(self, missing: str, app: Flask, sso_config):
        setattr(sso_config, missing, "")
        with app.test_request_context("/sso/login", method="GET"):
            response = SsoLogin().get()
        assert response[1] == 400

    @pytest.mark.parametrize("missing", ["JD_SSO_KEY", "JD_SSO_TOKEN", "JD_SSO_APP_URL"])
    def test_callback_400_when_field_missing(self, missing: str, app: Flask, sso_config):
        setattr(sso_config, missing, "")
        with app.test_request_context("/sso/callback", method="GET"):
            response = SsoCallback().get()
        assert response[1] == 400

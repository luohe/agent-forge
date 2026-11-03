"""Unit tests for ``services/jd_sso_service.py`` — JD SSO business rules.

Coverage:
- ``to_oauth_user_info`` — openid always lowercased (case-variant ERP pins
  must not split identity).
- ``is_jd_sso_bound`` — against a real ``sqlite_session`` with and without
  ``AccountIntegrate(provider="jd_sso")`` rows.
- ``assert_refresh_ticket_valid`` — the 决策-1 续期 guard in 4 branches:
  PASS when disabled, PASS when not bound, REJECT when ticket invalid,
  PASS+WARN when ssa is unreachable (fail-open, official SDK degrade semantics).
"""

import logging
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from sqlalchemy.orm import Session

from libs.jd_sso import JdSsoUserInfo, SsoServiceError, SsoTicketInvalidError
from models.account import Account, AccountIntegrate
from services.jd_sso_service import (
    JD_SSO_EXCHANGED_COOKIE_NAME,
    JD_SSO_PROVIDER,
    SsoRefreshRejectedError,
    assert_refresh_ticket_valid,
    is_jd_sso_bound,
    to_oauth_user_info,
)


class TestToOAuthUserInfo:
    def test_lowercases_username_to_openid(self):
        sso = JdSsoUserInfo(username="BJCHYA", email="bjchya@jd.com", fullname="张三")
        oauth = to_oauth_user_info(sso)
        assert oauth.id == "bjchya"
        assert oauth.email == "bjchya@jd.com"
        assert oauth.name == "张三"

    def test_already_lowercase_passes_through(self):
        sso = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")
        oauth = to_oauth_user_info(sso)
        assert oauth.id == "zhangsan"

    def test_mixed_case_normalizes(self):
        sso = JdSsoUserInfo(username="ZhangSan", email="zhangsan@jd.com", fullname="张三")
        oauth = to_oauth_user_info(sso)
        assert oauth.id == "zhangsan"

    def test_fullname_becomes_name(self):
        sso = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三丰")
        oauth = to_oauth_user_info(sso)
        assert oauth.name == "张三丰"


class TestIsJdSsoBound:
    """Bound/unbound detection against a real SQLite-backed session."""

    def test_returns_true_when_integrate_row_exists(self, sqlite_session: Session):
        account = Account(
            name="bound",
            email="bound@jd.com",
            password=None,
        )
        sqlite_session.add(account)
        sqlite_session.flush()
        sqlite_session.add(
            AccountIntegrate(
                account_id=account.id,
                provider=JD_SSO_PROVIDER,
                open_id=account.email.split("@")[0],
                encrypted_token="",
            )
        )
        sqlite_session.commit()

        assert is_jd_sso_bound(account.id, session=sqlite_session) is True

    def test_returns_false_for_missing_integrate(self, sqlite_session: Session):
        account = Account(
            name="unbound",
            email="unbound@jd.com",
            password=None,
        )
        sqlite_session.add(account)
        sqlite_session.commit()

        assert is_jd_sso_bound(account.id, session=sqlite_session) is False

    def test_returns_false_for_other_provider_binding(self, sqlite_session: Session):
        """GitHub binding should not count as jd_sso binding."""
        account = Account(
            name="github-bound",
            email="gh@jd.com",
            password=None,
        )
        sqlite_session.add(account)
        sqlite_session.flush()
        sqlite_session.add(
            AccountIntegrate(account_id=account.id, provider="github", open_id="gh123", encrypted_token="")
        )
        sqlite_session.commit()

        assert is_jd_sso_bound(account.id, session=sqlite_session) is False


class TestAssertRefreshTicketValid:
    """Four-branch test matrix for 决策-1 renewal guard.

    Branch list mirrors TRD §3.4:
      1. JD_SSO_ENABLED=false → immediate PASS, no redis, no DB, no ssa call.
      2. Token doesn't resolve to an account → PASS (downstream refresh_token
         raises its own 401).
      3. Account exists but no jd_sso binding → PASS (email/OAuth users).
      4. Bound + cookie valid  → PASS.
      5. Bound + cookie missing or invalid → SsoRefreshRejectedError.
      6. Bound + ssa unreachable → PASS + WARN log (fail-open).
    """

    @staticmethod
    def _make_request(
        cookies: dict[str, str] | None = None, args: dict[str, str] | None = None
    ) -> MagicMock:
        req = MagicMock()
        req.cookies = cookies or {}
        req.args = args or {}
        req.url = "https://agent-forge.jdtest.net/console/api/refresh-token"
        return req

    @patch("services.jd_sso_service.dify_config")
    def test_branch_1_disabled_short_circuits(self, mock_config: MagicMock):
        mock_config.JD_SSO_ENABLED = False
        session = MagicMock()

        # Must not even consult redis — patched as a sentinel that raises on call.
        with patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token") as m:
            assert_refresh_ticket_valid("rt", self._make_request(), session=session)
            m.assert_not_called()

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    def test_branch_2_unknown_token_passes_through(self, mock_lookup: MagicMock, mock_config: MagicMock):
        mock_config.JD_SSO_ENABLED = True
        mock_lookup.return_value = None

        assert_refresh_ticket_valid("rt", self._make_request(), session=MagicMock())

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    def test_branch_3_unbound_account_passes(self, mock_bound: MagicMock, mock_lookup: MagicMock, mock_config):
        mock_config.JD_SSO_ENABLED = True
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = False

        assert_refresh_ticket_valid("rt", self._make_request(), session=MagicMock())

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    @patch("services.jd_sso_service.verify_ticket")
    def test_branch_4_bound_with_valid_cookie_passes(
        self, mock_verify: MagicMock, mock_bound: MagicMock, mock_lookup: MagicMock, mock_config: MagicMock
    ):
        mock_config.JD_SSO_ENABLED = True
        mock_config.JD_SSO_COOKIE_NAME = "sso.jd.com"
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = True
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")

        request = self._make_request(cookies={"sso.jd.com": "BJ.VALID"})
        assert_refresh_ticket_valid("rt", request, session=MagicMock())
        mock_verify.assert_called_once()

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    @patch("services.jd_sso_service.verify_ticket")
    def test_exchanged_cookie_wins_over_official_cookie(
        self, mock_verify: MagicMock, mock_bound: MagicMock, mock_lookup: MagicMock, mock_config: MagicMock
    ):
        """Cross-domain precedence: the self-minted `jd_sso_exchanged_ticket`
        cookie (getTicket swap) outranks the official `sso.jd.com` cookie, which
        may hold a ticket from a DIFFERENT ssa environment — e.g. a production
        .jd.com residue in the browser while testing against ssa.jdtest.net.
        Replaying the residue would spuriously reject (observed 2026-11-04)."""
        mock_config.JD_SSO_ENABLED = True
        mock_config.JD_SSO_COOKIE_NAME = "sso.jd.com"
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = True
        mock_verify.return_value = JdSsoUserInfo(username="zhangsan", email="zhangsan@jd.com", fullname="张三")

        request = self._make_request(
            cookies={JD_SSO_EXCHANGED_COOKIE_NAME: "BJ.FORMAL-TEST", "sso.jd.com": "BJ.PROD-RESIDUE"}
        )
        assert_refresh_ticket_valid("rt", request, session=MagicMock())
        assert mock_verify.call_args.args[0] == "BJ.FORMAL-TEST"

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    def test_branch_5_bound_without_cookie_rejects(
        self, mock_bound: MagicMock, mock_lookup: MagicMock, mock_config: MagicMock
    ):
        mock_config.JD_SSO_ENABLED = True
        mock_config.JD_SSO_COOKIE_NAME = "sso.jd.com"
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = True

        with pytest.raises(SsoRefreshRejectedError) as exc_info:
            assert_refresh_ticket_valid("rt", self._make_request(), session=MagicMock())
        assert exc_info.value.message == "SSO 登录已过期,请重新登录"

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    @patch("services.jd_sso_service.verify_ticket")
    def test_branch_5_bound_with_invalid_cookie_rejects(
        self, mock_verify: MagicMock, mock_bound: MagicMock, mock_lookup: MagicMock, mock_config: MagicMock
    ):
        mock_config.JD_SSO_ENABLED = True
        mock_config.JD_SSO_COOKIE_NAME = "sso.jd.com"
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = True
        mock_verify.side_effect = SsoTicketInvalidError("ssa rejected ticket")

        request = self._make_request(cookies={"sso.jd.com": "BJ.FORGED"})
        with pytest.raises(SsoRefreshRejectedError) as exc_info:
            assert_refresh_ticket_valid("rt", request, session=MagicMock())
        assert exc_info.value.message == "SSO 登录已过期,请重新登录"

    @patch("services.jd_sso_service.dify_config")
    @patch("services.jd_sso_service.AccountService.get_account_id_by_refresh_token")
    @patch("services.jd_sso_service.is_jd_sso_bound")
    @patch("services.jd_sso_service.verify_ticket")
    def test_branch_6_ssa_unreachable_fails_open_with_warn(
        self,
        mock_verify: MagicMock,
        mock_bound: MagicMock,
        mock_lookup: MagicMock,
        mock_config: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        mock_config.JD_SSO_ENABLED = True
        mock_config.JD_SSO_COOKIE_NAME = "sso.jd.com"
        mock_lookup.return_value = "acc-1"
        mock_bound.return_value = True
        mock_verify.side_effect = SsoServiceError("ssa unreachable")

        request = self._make_request(cookies={"sso.jd.com": "BJ.ANY"})
        with caplog.at_level(logging.WARNING, logger="services.jd_sso_service"):
            assert_refresh_ticket_valid("rt", request, session=MagicMock())  # Should NOT raise

        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        # Must embed context but never the ticket itself
        assert "acc-1" in warnings[0].getMessage()
        assert "BJ.ANY" not in warnings[0].getMessage()

    def test_rejected_error_message_is_stable(self):
        """D-3 wording stability: downstream copy must not drift across edits."""
        err = SsoRefreshRejectedError("SSO 登录已过期,请重新登录")
        assert str(err) == "SSO 登录已过期,请重新登录"
        assert err.message == "SSO 登录已过期,请重新登录"


class TestEndpointImportGuard:
    """Boot-time sanity: importing the service module must not touch DB/network."""

    def test_module_imports_cleanly_when_enabled(self, app: Flask):
        # If the import path is broken (typo/cycle), the test fails at import
        # time — pytest won't even reach here. This test exists as a registry
        # signal that the module is importable in a bare Flask app context.
        import services.jd_sso_service as s

        assert s.JD_SSO_PROVIDER == "jd_sso"

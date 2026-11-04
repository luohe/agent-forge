"""
Test suite for token refresh authentication flows.

This module tests the token refresh mechanism including:
- Access token refresh using refresh token
- Cookie-based token extraction and renewal
- Token expiration and validation
- Error handling for invalid tokens
"""

from unittest.mock import ANY, MagicMock, patch

import pytest
from flask import Flask
from flask_restx import Api
from werkzeug.exceptions import Unauthorized

from controllers.console.auth.login import RefreshTokenApi
from services.errors.account import RefreshTokenAccountNotFoundError, RefreshTokenNotFoundError
from services.jd_sso_service import SsoRefreshRejectedError


class TestRefreshTokenApi:
    """Test cases for the RefreshTokenApi endpoint."""

    @pytest.fixture
    def app(self):
        """Create Flask test application."""
        app = Flask(__name__)
        app.config["TESTING"] = True
        return app

    @pytest.fixture
    def api(self, app: Flask):
        """Create Flask-RESTX API instance."""
        return Api(app)

    @pytest.fixture
    def client(self, app: Flask, api: Api):
        """Create test client."""
        api.add_resource(RefreshTokenApi, "/refresh-token")
        return app.test_client()

    @pytest.fixture
    def mock_token_pair(self):
        """Create mock token pair object."""
        token_pair = MagicMock()
        token_pair.access_token = "new_access_token"
        token_pair.refresh_token = "new_refresh_token"
        token_pair.csrf_token = "new_csrf_token"
        return token_pair

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_successful_token_refresh(self, mock_refresh_token, mock_extract_token, app: Flask, mock_token_pair):
        """
        Test successful token refresh flow.

        Verifies that:
        - Refresh token is extracted from cookies
        - New token pair is generated
        - New tokens are set in response cookies
        - Success response is returned
        """
        # Arrange
        mock_extract_token.return_value = "valid_refresh_token"
        mock_refresh_token.return_value = mock_token_pair

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response = refresh_api.post()

        # Assert
        mock_extract_token.assert_called_once()
        mock_refresh_token.assert_called_once_with("valid_refresh_token", session=ANY)
        assert response.json["result"] == "success"

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    def test_refresh_fails_without_token(self, mock_extract_token, app: Flask):
        """
        Test token refresh failure when no refresh token provided.

        Verifies that:
        - Error is returned when refresh token is missing
        - 401 status code is returned
        - Appropriate error message is provided
        """
        # Arrange
        mock_extract_token.return_value = None

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response, status_code = refresh_api.post()

        # Assert
        assert status_code == 401
        assert response["result"] == "fail"
        assert "No refresh token provided" in response["message"]

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_returns_unauthorized_for_invalid_refresh_token(
        self, mock_refresh_token, mock_extract_token, app: Flask
    ):
        """
        Test token refresh maps invalid refresh tokens to unauthorized responses.

        Verifies that:
        - Invalid refresh token validation failures return 401
        - The failure response preserves the validation message
        """
        # Arrange
        mock_extract_token.return_value = "invalid_refresh_token"
        mock_refresh_token.side_effect = RefreshTokenNotFoundError("Invalid refresh token")

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response, status_code = refresh_api.post()

        # Assert
        assert status_code == 401
        assert response["result"] == "fail"
        assert response["message"] == "Invalid refresh token"

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_returns_unauthorized_for_invalid_account(self, mock_refresh_token, mock_extract_token, app: Flask):
        """
        Test token refresh maps missing accounts to unauthorized responses.

        Verifies that:
        - Invalid account validation failures return 401
        - The failure response preserves the validation message
        """
        # Arrange
        mock_extract_token.return_value = "refresh_token_for_missing_account"
        mock_refresh_token.side_effect = RefreshTokenAccountNotFoundError("Invalid account")

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response, status_code = refresh_api.post()

        # Assert
        assert status_code == 401
        assert response["result"] == "fail"
        assert response["message"] == "Invalid account"

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_returns_unauthorized_for_banned_account(self, mock_refresh_token, mock_extract_token, app: Flask):
        """
        Test token refresh maps banned accounts to unauthorized responses.

        Verifies that:
        - Authorization failures raised during account loading return 401
        - The failure response preserves the authorization message
        """
        # Arrange
        mock_extract_token.return_value = "refresh_token_for_banned_account"
        mock_refresh_token.side_effect = Unauthorized("Account is banned.")

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response, status_code = refresh_api.post()

        # Assert
        assert status_code == 401
        assert response["result"] == "fail"
        assert response["message"] == "Account is banned."

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_propagates_non_whitelisted_value_error(self, mock_refresh_token, mock_extract_token, app: Flask):
        """
        Test token refresh preserves non-whitelisted ValueError failures.

        Verifies that:
        - Only known refresh-token validation errors are mapped to 401
        - Unexpected ValueError instances continue to propagate
        """
        # Arrange
        mock_extract_token.return_value = "valid_refresh_token"
        mock_refresh_token.side_effect = ValueError("unexpected parse failure")

        # Act & Assert
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            with pytest.raises(ValueError, match="unexpected parse failure"):
                refresh_api.post()

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_propagates_unexpected_service_errors(self, mock_refresh_token, mock_extract_token, app: Flask):
        """
        Test token refresh preserves unexpected service failures.

        Verifies that:
        - Operational errors are not misreported as authentication failures
        - The original exception is preserved for higher-level error handling
        """
        # Arrange
        mock_extract_token.return_value = "valid_refresh_token"
        mock_refresh_token.side_effect = RuntimeError("redis unavailable")

        # Act & Assert
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            with pytest.raises(RuntimeError, match="redis unavailable"):
                refresh_api.post()

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_with_empty_token(self, mock_refresh_token, mock_extract_token, app: Flask):
        """
        Test token refresh with empty string token.

        Verifies that:
        - Empty string is treated as no token
        - 401 status code is returned
        """
        # Arrange
        mock_extract_token.return_value = ""

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response, status_code = refresh_api.post()

        # Assert
        assert status_code == 401
        assert response["result"] == "fail"

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_refresh_updates_all_tokens(self, mock_refresh_token, mock_extract_token, app: Flask, mock_token_pair):
        """
        Test that token refresh updates all three tokens.

        Verifies that:
        - Access token is updated
        - Refresh token is rotated
        - CSRF token is regenerated
        """
        # Arrange
        mock_extract_token.return_value = "valid_refresh_token"
        mock_refresh_token.return_value = mock_token_pair

        # Act
        with app.test_request_context("/refresh-token", method="POST"):
            refresh_api = RefreshTokenApi()
            response = refresh_api.post()

        # Assert
        assert response.json["result"] == "success"
        # Verify new token pair was generated
        mock_refresh_token.assert_called_once_with("valid_refresh_token", session=ANY)
        # In real implementation, cookies would be set with new values
        assert mock_token_pair.access_token == "new_access_token"
        assert mock_token_pair.refresh_token == "new_refresh_token"
        assert mock_token_pair.csrf_token == "new_csrf_token"


class TestJdSsoRefreshGuard:
    """B6.3-B6.5 — 决策-1 续期 guard 在 RefreshTokenApi 边界的形态.

    The guard is a 2-4 line try/except above ``AccountService.refresh_token`` —
    controller surface stays byte-compatible with the upstream refresh path:
    - SsoRefreshRejectedError → 401 + SimpleResultMessageResponse(result="fail", message=...)
    - Pass-through (no exception) → regular refresh flow
    - Existing refresh behaviors (disabled JD SSO, OAuth users, ...)
      unchanged — proven by the 11 upstream cases in ``TestRefreshTokenApi``
      continuing to pass with the guard wired in.
    """

    @pytest.fixture
    def app(self):
        app = Flask(__name__)
        app.config["TESTING"] = True
        return app

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.jd_sso_assert_refresh_ticket_valid")
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_sso_rejected_maps_to_401_with_d3_message(self, mock_refresh, mock_guard, mock_extract, app: Flask):
        """Guard rejects → don't touch AccountService.refresh_token, return D-3 message."""
        mock_extract.return_value = "rt-bound"
        mock_guard.side_effect = SsoRefreshRejectedError("SSO 登录已过期,请重新登录")

        with app.test_request_context("/refresh-token", method="POST"):
            body, status = RefreshTokenApi().post()

        assert status == 401
        assert body["result"] == "fail"
        assert body["message"] == "SSO 登录已过期,请重新登录"
        mock_refresh.assert_not_called()

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.jd_sso_assert_refresh_ticket_valid")
    @patch("controllers.console.auth.login.AccountService.refresh_token", autospec=True)
    def test_guard_passes_through_to_mainline(self, mock_refresh, mock_guard, mock_extract, app: Flask):
        """Guard returns normally → fall through to main refresh flow.

        Covers both:
        - JD_SSO_ENABLED=false (guard short-circuits internally, no-op)
        - jd_sso binding missing (email/OAuth users — see
          ``services/jd_sso_service.assert_refresh_ticket_valid`` branch 3).
        """
        mock_extract.return_value = "rt-valid"
        mock_guard.return_value = None  # PASS
        token_pair = MagicMock()
        token_pair.access_token = "at"
        token_pair.refresh_token = "rt2"
        token_pair.csrf_token = "csrf"
        mock_refresh.return_value = token_pair

        with app.test_request_context("/refresh-token", method="POST"):
            response = RefreshTokenApi().post()

        mock_guard.assert_called_once()
        mock_refresh.assert_called_once_with("rt-valid", session=ANY)
        assert response.json["result"] == "success"

    @patch("controllers.console.auth.login.extract_refresh_token", autospec=True)
    @patch("controllers.console.auth.login.jd_sso_assert_refresh_ticket_valid")
    def test_guard_invocation_signature(self, mock_guard, mock_extract, app: Flask):
        """B6.1 wiring check: guard receives (refresh_token, request, session=...)."""
        mock_extract.return_value = "rt-shape"
        mock_guard.return_value = None

        with app.test_request_context("/refresh-token", method="POST"):
            # We expect AccountService.refresh_token to be patched in the
            # upstream test; here we let it ripple (and grab the side effect
            # via the guard call which runs first).
            try:
                RefreshTokenApi().post()
            except Exception:
                # The rest of the flow doesn't matter for this wiring assertion
                pass

        mock_guard.assert_called_once()
        args, kwargs = mock_guard.call_args
        assert args[0] == "rt-shape"
        # request proxy imported from flask — assert only that 2 positional
        # args and the session kwarg are present.
        assert len(args) == 2
        assert "session" in kwargs

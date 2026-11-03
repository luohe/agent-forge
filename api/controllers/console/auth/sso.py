"""JD Unified SSO console endpoints — thin Flask adapter.

Two GET endpoints:
- ``/console/api/sso/login``     → 302 to the ssa login page with ReturnUrl.
- ``/console/api/sso/callback``  → reads the sso cookie, calls verifyTicket,
  then hands off to the shared :func:`_generate_account` pipeline (zero
  behavior change vs GitHub/Google OAuth — same binding/table/token semantics).

All business rules live in :mod:`services.jd_sso_service` and the reused
:mod:`controllers.console.auth.oauth` helpers. This file is strictly transport
+ response formatting (PoEAA Gateway-at-the-edge).

Contract: docs/action/需求开发/03-TRD/console-jd-sso-login-backend.md §3.3.
"""

import logging
import urllib.parse

from flask import redirect, request
from flask_restx import Resource
from pydantic import BaseModel, Field
from werkzeug.exceptions import Unauthorized
from werkzeug.wrappers import Response

from configs import dify_config
from controllers.common.fields import RedirectResponse
from controllers.common.schema import query_params_from_model, register_response_schema_model, register_schema_models
from extensions.ext_database import db
from libs.datetime_utils import naive_utc_now
from libs.jd_sso import SsoServiceError, SsoTicketInvalidError, verify_ticket
from libs.oauth import decode_oauth_state, encode_oauth_state
from models import AccountStatus
from services.account_service import AccountService, RegisterService, TenantService
from services.errors.account import AccountNotFoundError, AccountRegisterError, SeatsLimitExceededError
from services.errors.workspace import WorkSpaceNotAllowedCreateError, WorkSpaceNotFoundError
from services.jd_sso_service import JD_SSO_PROVIDER, to_oauth_user_info

from .. import console_ns
from .oauth import (
    _generate_account,
    _get_redirect_target,
    _redirect_with_console_session,
    _validated_language,
    _validated_timezone,
)

logger = logging.getLogger(__name__)

_SSO_DISABLED_400 = ({"error": "SSO login is not enabled"}, 400)
_SSO_FAILURE_MESSAGE = "SSO 登录失败,请重试"
_SSO_SERVICE_DOWN_MESSAGE = "SSO 登录服务暂不可用,请稍后重试"


class SsoLoginQuery(BaseModel):
    invite_token: str | None = Field(default=None, description="Optional invitation token")
    timezone: str | None = Field(default=None, description="Preferred timezone")
    language: str | None = Field(default=None, description="Preferred interface language")
    redirect_url: str | None = Field(default=None, description="Relative page to resume after login")


class SsoCallbackQuery(BaseModel):
    state: str | None = Field(default=None, description="Echo state carried through the ssa ReturnUrl")


register_schema_models(console_ns, SsoLoginQuery, SsoCallbackQuery)
register_response_schema_model(console_ns, RedirectResponse)


def _sso_is_usable() -> bool:
    """JD SSO is a real login method only when enabled AND fully credentialed.

    Partial config (`JD_SSO_ENABLED=true` + KEY/TOKEN/APP_URL blank) must gate
    endpoints off with 400 even though the service still boots (decision D-7,
    graceful degradation).
    """
    return bool(
        dify_config.JD_SSO_ENABLED
        and dify_config.JD_SSO_KEY
        and dify_config.JD_SSO_TOKEN
        and dify_config.JD_SSO_APP_URL
    )


def _build_callback_url() -> str:
    return dify_config.CONSOLE_API_URL + "/console/api/sso/callback"


def _redirect_signin_with_message(message: str) -> Response:
    return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message={urllib.parse.quote(message)}")


@console_ns.route("/sso/login")
class SsoLogin(Resource):
    @console_ns.doc("sso_login")
    @console_ns.doc(description="Redirect to ssa.jd.com for JD SSO login")
    @console_ns.doc(params=query_params_from_model(SsoLoginQuery))
    @console_ns.response(302, "Redirect to ssa login page", console_ns.models[RedirectResponse.__name__])
    @console_ns.response(400, "SSO login disabled")
    def get(self):
        if not _sso_is_usable():
            return _SSO_DISABLED_400

        invite_token = request.args.get("invite_token") or None
        timezone = _validated_timezone(request.args.get("timezone") or None)
        language = _validated_language(request.args.get("language") or None)
        redirect_url = request.args.get("redirect_url") or None

        state = encode_oauth_state(
            invite_token=invite_token,
            timezone=timezone,
            language=language,
            redirect_url=redirect_url,
        )

        callback_url = _build_callback_url()
        if state:
            callback_url = f"{callback_url}?state={urllib.parse.quote(state, safe='')}"

        # URL-encode the whole callback (including its own query) so ssa treats
        # it as an opaque string. Decision D-4: ssa preserves the inner query
        # verbatim when it issues the 302 back (verified 2026-11-04 against
        # ssa.jdtest.net).
        target = f"{dify_config.JD_SSO_LOGIN_URL}?ReturnUrl={urllib.parse.quote(callback_url, safe='')}"
        return redirect(target)


@console_ns.route("/sso/callback")
class SsoCallback(Resource):
    @console_ns.doc("sso_callback")
    @console_ns.doc(description="Handle ssa callback and complete JD SSO login")
    @console_ns.doc(params=query_params_from_model(SsoCallbackQuery))
    @console_ns.response(302, "Redirect to console with session cookies", console_ns.models[RedirectResponse.__name__])
    @console_ns.response(400, "SSO login disabled")
    def get(self):
        if not _sso_is_usable():
            return _SSO_DISABLED_400

        state = request.args.get("state")
        oauth_state = decode_oauth_state(state)
        invite_token = oauth_state.get("invite_token")
        timezone = _validated_timezone(oauth_state.get("timezone"))
        language = _validated_language(oauth_state.get("language"))
        redirect_url = oauth_state.get("redirect_url")

        ticket = request.cookies.get(dify_config.JD_SSO_COOKIE_NAME)
        if not ticket:
            # User arrived at /callback without ever logging into ssa. Never
            # include any detail that could aid ticket enumeration.
            return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)

        try:
            user_info = verify_ticket(
                ticket,
                request.url,
                app_key=dify_config.JD_SSO_KEY,
                app_token=dify_config.JD_SSO_TOKEN,
                app_url=dify_config.JD_SSO_APP_URL,
            )
        except SsoTicketInvalidError:
            # Don't echo the ticket or upstream reason — only the safe banner.
            logger.warning("JD SSO ticket rejected by ssa during callback")
            return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)
        except SsoServiceError:
            # ssa is unreachable / 5xx / malformed. Distinguish from "ticket
            # invalid" so the user knows to retry, not to retype credentials.
            logger.warning("JD SSO verifyTicket service error during callback")
            return _redirect_signin_with_message(_SSO_SERVICE_DOWN_MESSAGE)

        oauth_user = to_oauth_user_info(user_info)

        # The invite branch below mirrors oauth.py:212-232 verbatim — kept
        # inline to avoid touching the upstream OAuth flow, at the cost of
        # ~20 lines of duplication (TRD §3.3 trade-off).
        if invite_token and RegisterService.is_valid_invite_token(invite_token):
            invitation = RegisterService.get_invitation_if_token_valid(
                None,
                None,
                invite_token,
                session=db.session(),
            )
            if not invitation:
                return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Invalid invitation token.")
            if invitation["data"]["email"].lower() != oauth_user.email.lower():
                message = "This invitation was sent to another account. Please sign in with the invited account."
                query = urllib.parse.urlencode({"message": message, "invite_token": invite_token})
                return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?{query}")

            account = invitation["account"]
            if account.status == AccountStatus.BANNED:
                return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Account is banned.")

            AccountService.link_account_integrate(JD_SSO_PROVIDER, oauth_user.id, account, session=db.session())
            target_url = f"{dify_config.CONSOLE_WEB_URL}/signin/invite-settings?invite_token={invite_token}"
            return _redirect_with_console_session(account, target_url)

        try:
            account, oauth_new_user = _generate_account(
                JD_SSO_PROVIDER,
                oauth_user,
                timezone=timezone,
                language=language,
            )
        except AccountNotFoundError:
            return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Account not found.")
        except (WorkSpaceNotFoundError, WorkSpaceNotAllowedCreateError):
            return redirect(
                f"{dify_config.CONSOLE_WEB_URL}/signin"
                "?message=Workspace not found, please contact system admin to invite you to join in a workspace."
            )
        except SeatsLimitExceededError:
            return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Licensed seats limit exceeded.")
        except AccountRegisterError as e:
            return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message={e.description}")

        if account.status == AccountStatus.BANNED:
            return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Account is banned.")

        if account.status == AccountStatus.PENDING:
            account.status = AccountStatus.ACTIVE
            account.initialized_at = naive_utc_now()
            db.session.commit()

        try:
            TenantService.create_owner_tenant_if_not_exist(account, session=db.session())
        except Unauthorized:
            return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message=Workspace not found.")
        except WorkSpaceNotAllowedCreateError:
            return redirect(
                f"{dify_config.CONSOLE_WEB_URL}/signin"
                "?message=Workspace not found, please contact system admin to invite you to join in a workspace."
            )

        target_url = _get_redirect_target(redirect_url)
        query_char = "&" if "?" in target_url else "?"
        target_url = f"{target_url}{query_char}oauth_new_user={str(oauth_new_user).lower()}"
        return _redirect_with_console_session(account, target_url)

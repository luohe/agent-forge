"""JD Unified SSO console endpoints — thin Flask adapter.

Two GET endpoints:
- ``/console/api/sso/login``     → 302 to the ssa login page with ReturnUrl.
- ``/console/api/sso/callback``  → reads the ticket from the sso cookie or the
  cross-domain ``sso_service_ticket`` query param (ssa falls back to query
  pass-through when the console domain is outside the jd.com cookie scope),
  calls verifyTicket, then hands off to the shared :func:`_generate_account`
  pipeline (zero behavior change vs GitHub/Google OAuth — same
  binding/table/token semantics).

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
from libs.jd_sso import SsoServiceError, SsoTicketInvalidError, exchange_service_ticket, verify_ticket
from libs.oauth import decode_oauth_state, encode_oauth_state
from models import AccountStatus
from services.account_service import AccountService, RegisterService, TenantService
from services.errors.account import AccountNotFoundError, AccountRegisterError, SeatsLimitExceededError
from services.errors.workspace import WorkSpaceNotAllowedCreateError, WorkSpaceNotFoundError
from services.jd_sso_service import JD_SSO_EXCHANGED_COOKIE_NAME, JD_SSO_PROVIDER, to_oauth_user_info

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
    sso_service_ticket: str | None = Field(
        default=None,
        description="Cross-domain ticket handoff — set by ssa when the console host is outside the cookie scope",
    )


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
    # CONSOLE_API_URL 显式配置优先;未配置时回退到当前请求的 host —— ProxyFix 已从
    # X-Forwarded-Host/Proto 还原出用户真实访问的 host/scheme,零配置即可拼出完整
    # 回调,换域名/多域名自动适配。多层代理把 scheme 降级成 http 时,显式配置覆盖。
    base = dify_config.CONSOLE_API_URL or request.host_url.rstrip("/")
    return base + "/console/api/sso/callback"


def _redirect_signin_with_message(message: str) -> Response:
    return redirect(f"{dify_config.CONSOLE_WEB_URL}/signin?message={urllib.parse.quote(message)}")


def _attach_exchanged_ticket_cookie(response: Response, ticket: str | None) -> Response:
    """Persist a freshly-exchanged formal sso ticket as a host-only cookie.

    Only the cross-domain path yields a new ticket (ssa cannot plant the
    `sso.jd.com` cookie into an off-scope domain, so we mint it after the
    getTicket swap). The 决策-1 refresh guard later replays this cookie for
    re-verification. Uses a DISTINCT name from `sso.jd.com` so it never
    collides with a same-named cookie from another domain scope (see
    services.jd_sso_service.JD_SSO_EXCHANGED_COOKIE_NAME). Host-only (no
    Domain attr) so it binds to the console host regardless of port; Secure
    follows the console web scheme.
    """
    if ticket:
        response.set_cookie(
            JD_SSO_EXCHANGED_COOKIE_NAME,
            ticket,
            httponly=True,
            secure=dify_config.CONSOLE_WEB_URL.startswith("https://"),
            samesite="Lax",
        )
    return response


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
        # 最后防线:正常情况下 CONSOLE_API_URL 或请求 host 推导都能拼出完整 http(s)
        # 地址;只有两者都拿不到(Host 头异常/多层代理 scheme 丢失)才会是相对路径
        # —— 这种 URL 会被 ssa「任意 URL 跳转漏洞修复」拒跳、打回 /tips 页(报错含糊)。
        # 这里在发起跳转前拦下,给明确指引。
        if not callback_url.startswith(("http://", "https://")):
            return (
                {
                    "error": "JD SSO 回调地址不完整(无法从请求推导出完整 http(s) 地址):"
                    "请显式配置 CONSOLE_API_URL 为实例完整地址(如 http://<实例域名>,不带末尾斜杠)"
                },
                500,
            )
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

        # Cross-domain handoff: ssa appends a one-shot `sso_service_ticket`
        # (30s TTL) to the ReturnUrl when the console host is outside the ssa
        # cookie scope. That service ticket is NOT the verifiable `sso.jd.com`
        # ticket — it must first be swapped via ssa getTicket (§5.3). Same-domain
        # path: ssa plants the cookie directly and it carries the formal ticket.
        service_ticket = request.args.get("sso_service_ticket")
        cookie_ticket = request.cookies.get(dify_config.JD_SSO_COOKIE_NAME)
        if not service_ticket and not cookie_ticket:
            # User arrived at /callback without ever logging into ssa. Never
            # include any detail that could aid ticket enumeration.
            return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)

        # The `url` sign-field correlates the call with the user-facing page on
        # ssa's side. Rebuild the clean ReturnUrl (without the one-shot ticket
        # query) so it reads as the address the user actually navigated to.
        callback_url_for_verify = _build_callback_url()
        if state:
            callback_url_for_verify = f"{callback_url_for_verify}?state={urllib.parse.quote(state, safe='')}"

        try:
            exchanged_ticket: str | None = None
            if service_ticket:
                # Precedence: the query service ticket is what ssa JUST minted
                # for this callback; a stale long-TTL cookie must not shadow it.
                exchanged_ticket = exchange_service_ticket(
                    service_ticket,
                    callback_url_for_verify,
                    app_key=dify_config.JD_SSO_KEY,
                    app_token=dify_config.JD_SSO_TOKEN,
                    app_url=dify_config.JD_SSO_APP_URL,
                )
                ticket = exchanged_ticket
            else:
                ticket = cookie_ticket
            assert ticket is not None
            user_info = verify_ticket(
                ticket,
                callback_url_for_verify,
                app_key=dify_config.JD_SSO_KEY,
                app_token=dify_config.JD_SSO_TOKEN,
                app_url=dify_config.JD_SSO_APP_URL,
            )
        except SsoTicketInvalidError as e:
            # Don't echo the ticket or upstream reason — only the safe banner.
            # Exception message only carries machine code (B5.6: no ticket / REQ_MSG).
            logger.warning("JD SSO ticket rejected by ssa during callback: %s", e)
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
            response = _redirect_with_console_session(account, target_url)
            return _attach_exchanged_ticket_cookie(response, exchanged_ticket)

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
        # `redirect_url` is usually a same-origin relative path (e.g.
        # /agents/<id>/access carried over from the /signin query). This handler
        # runs on CONSOLE_API_URL, so a bare relative Location would be resolved
        # by the browser against the API origin (locally :5001) instead of the
        # web app (:3000). Anchor relative targets on CONSOLE_WEB_URL.
        if target_url.startswith("/") and not target_url.startswith("//"):
            target_url = f"{dify_config.CONSOLE_WEB_URL.rstrip('/')}{target_url}"
        query_char = "&" if "?" in target_url else "?"
        target_url = f"{target_url}{query_char}oauth_new_user={str(oauth_new_user).lower()}"
        return _attach_exchanged_ticket_cookie(_redirect_with_console_session(account, target_url), exchanged_ticket)

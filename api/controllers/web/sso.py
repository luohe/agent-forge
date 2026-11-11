"""JD Unified SSO webapp endpoints — thin Flask adapter.

Two GET endpoints (自研:老 Dify webapp SSO 走企业插件 SAML/OIDC/OAuth2,
不可恢复;本文件用京东 ssa 复用 console 已验证的验票/建号管线):

- ``/api/sso/login``     → 302 到 ssa,state 透传回跳的 agent 页路径。
- ``/api/sso/callback``  → 验票 → ``to_oauth_user_info`` → ``_generate_account``
  (provider=jd_sso,占席位,与 console 登录同源同表)→ ``WebAppAuthService.login_external``
  签发 webapp 访问令牌 cookie → 302 回 ``redirect_url``。

业务规则复用 :mod:`services.jd_sso_service`、:mod:`libs.jd_sso` 与共享的
``_generate_account``。本文件只做传输 + 响应格式化(PoEAA Gateway-at-the-edge)。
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
from controllers.console.auth.oauth import _generate_account
from controllers.web import web_ns
from extensions.ext_database import db
from libs.datetime_utils import naive_utc_now
from libs.jd_sso import SsoServiceError, SsoTicketInvalidError, exchange_service_ticket, verify_ticket
from libs.oauth import decode_oauth_state, encode_oauth_state
from libs.token import set_webapp_access_token_to_cookie
from models import AccountStatus
from models.model import Site as SiteModel
from services.account_service import TenantService
from services.errors.account import AccountNotFoundError, AccountRegisterError, SeatsLimitExceededError
from services.errors.workspace import WorkSpaceNotAllowedCreateError, WorkSpaceNotFoundError
from services.jd_sso_service import JD_SSO_EXCHANGED_COOKIE_NAME, JD_SSO_PROVIDER, to_oauth_user_info
from services.webapp_auth_service import WebAppAccessMode, WebAppAuthService

logger = logging.getLogger(__name__)

# SSO 开关概念已删除(决策 8):此消息覆盖站点不存在/public 站点/平台 ssa 未配置三类拒绝。
_SSO_UNAVAILABLE_MESSAGE = "SSO 登录不可用"
_SSO_FAILURE_MESSAGE = "SSO 登录失败,请重试"
_SSO_SERVICE_DOWN_MESSAGE = "SSO 登录服务暂不可用,请稍后重试"


class SsoLoginQuery(BaseModel):
    app_code: str | None = Field(default=None, description="Web app code (site code)")
    redirect_url: str | None = Field(default=None, description="Agent page to resume after login")


class SsoCallbackQuery(BaseModel):
    state: str | None = Field(default=None, description="Echo state carried through the ssa ReturnUrl")
    sso_service_ticket: str | None = Field(
        default=None,
        description="Cross-domain ticket handoff — set by ssa when the webapp host is outside the cookie scope",
    )


register_schema_models(web_ns, SsoLoginQuery, SsoCallbackQuery)
register_response_schema_model(web_ns, RedirectResponse)


def _sso_is_usable() -> bool:
    """JD SSO is usable only when enabled AND fully credentialed (D-7 优雅降级)。"""
    return bool(
        dify_config.JD_SSO_ENABLED
        and dify_config.JD_SSO_KEY
        and dify_config.JD_SSO_TOKEN
        and dify_config.JD_SSO_APP_URL
    )


def _build_callback_url() -> str:
    # 同 console 侧:CONSOLE_API_URL 配置优先,未配置时从请求 host 推导(ProxyFix 已
    # 还原真实 host/scheme),零配置拼完整回调。
    base = dify_config.CONSOLE_API_URL or request.host_url.rstrip("/")
    return base + "/api/sso/callback"


def _redirect_signin_with_message(message: str) -> Response:
    return redirect(f"{dify_config.APP_WEB_URL}/webapp-signin?message={urllib.parse.quote(message)}")


def _resolve_redirect_target(redirect_url: str | None) -> str:
    """Resolve the post-login target against APP_WEB_URL,防开放重定向。"""
    if not redirect_url:
        return dify_config.APP_WEB_URL

    parsed = urllib.parse.urlsplit(redirect_url)
    normalized = redirect_url.lstrip().replace("\\", "/")
    if not parsed.scheme and not parsed.netloc and not normalized.startswith("//"):
        path = redirect_url if redirect_url.startswith("/") else f"/{redirect_url}"
        return f"{dify_config.APP_WEB_URL.rstrip('/')}{path}"

    redirect_origin = f"{parsed.scheme}://{parsed.netloc}"
    web_origin = urllib.parse.urlsplit(dify_config.APP_WEB_URL)
    web_origin_str = f"{web_origin.scheme}://{web_origin.netloc}"
    if redirect_origin == web_origin_str:
        return redirect_url
    return dify_config.APP_WEB_URL


def _attach_exchanged_ticket_cookie(response: Response, ticket: str | None) -> Response:
    if ticket:
        response.set_cookie(
            JD_SSO_EXCHANGED_COOKIE_NAME,
            ticket,
            httponly=True,
            secure=dify_config.CONSOLE_WEB_URL.startswith("https://"),
            samesite="Lax",
        )
    return response


@web_ns.route("/sso/login")
class SsoLogin(Resource):
    @web_ns.doc("web_app_sso_login")
    @web_ns.doc(description="Redirect to ssa.jd.com for JD SSO login")
    @web_ns.doc(params=query_params_from_model(SsoLoginQuery))
    # 整页跳转型接口:失败不能回裸 JSON,一律 302 回登录页并附 message。
    @web_ns.response(302, "Redirect to ssa login page", web_ns.models[RedirectResponse.__name__])
    def get(self):
        if not _sso_is_usable():
            return _redirect_signin_with_message(_SSO_UNAVAILABLE_MESSAGE)

        app_code = request.args.get("app_code") or None
        redirect_url = request.args.get("redirect_url") or None

        # SSO 是 webapp 唯一登录入口,可用性由访问模式直接决定(决策 8):
        # public 站点匿名可达、无需登录,SSO 登录对其毫无意义,拒绝;非 public 放开。
        if app_code:
            site = db.session.scalar(
                db.select(SiteModel).where(SiteModel.code == app_code, SiteModel.status == "normal")
            )
            if not site or site.access_mode == WebAppAccessMode.PUBLIC:
                return _redirect_signin_with_message(_SSO_UNAVAILABLE_MESSAGE)

        state = encode_oauth_state(redirect_url=redirect_url)

        callback_url = _build_callback_url()
        # 同 console 侧的最后防线:配置 + host 推导都拿不到完整地址时,ssa 会拒跳并
        # 打回 /tips 页;web 侧约定失败不回裸 JSON,302 回登录页附明确 message。
        if not callback_url.startswith(("http://", "https://")):
            return _redirect_signin_with_message(
                "SSO 回调地址不完整:无法从请求推导出完整 http(s) 地址,请显式配置 CONSOLE_API_URL(不带末尾斜杠)"
            )
        if state:
            callback_url = f"{callback_url}?state={urllib.parse.quote(state, safe='')}"

        target = f"{dify_config.JD_SSO_LOGIN_URL}?ReturnUrl={urllib.parse.quote(callback_url, safe='')}"
        return redirect(target)


@web_ns.route("/sso/callback")
class SsoCallback(Resource):
    @web_ns.doc("web_app_sso_callback")
    @web_ns.doc(description="Handle ssa callback and complete JD SSO login")
    @web_ns.doc(params=query_params_from_model(SsoCallbackQuery))
    @web_ns.response(
        302,
        "Redirect back to the agent page with a webapp access token cookie",
        web_ns.models[RedirectResponse.__name__],
    )
    # 同 login 接口,失败 302 回登录页附 message,不回裸 JSON。
    def get(self):
        if not _sso_is_usable():
            return _redirect_signin_with_message(_SSO_UNAVAILABLE_MESSAGE)

        state = request.args.get("state")
        oauth_state = decode_oauth_state(state)
        redirect_url = oauth_state.get("redirect_url")

        service_ticket = request.args.get("sso_service_ticket")
        cookie_ticket = request.cookies.get(dify_config.JD_SSO_COOKIE_NAME)
        if not service_ticket and not cookie_ticket:
            return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)

        callback_url_for_verify = _build_callback_url()
        if state:
            callback_url_for_verify = f"{callback_url_for_verify}?state={urllib.parse.quote(state, safe='')}"

        try:
            exchanged_ticket: str | None = None
            if service_ticket:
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
            # 上面已保证 ticket 二选一非空;此处显式守卫代替 assert,保留类型收窄。
            if ticket is None:
                return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)
            user_info = verify_ticket(
                ticket,
                callback_url_for_verify,
                app_key=dify_config.JD_SSO_KEY,
                app_token=dify_config.JD_SSO_TOKEN,
                app_url=dify_config.JD_SSO_APP_URL,
            )
        except SsoTicketInvalidError as e:
            logger.warning("JD SSO ticket rejected by ssa during webapp callback: %s", e)
            return _redirect_signin_with_message(_SSO_FAILURE_MESSAGE)
        except SsoServiceError:
            logger.warning("JD SSO verifyTicket service error during webapp callback")
            return _redirect_signin_with_message(_SSO_SERVICE_DOWN_MESSAGE)

        oauth_user = to_oauth_user_info(user_info)

        try:
            account, _ = _generate_account(JD_SSO_PROVIDER, oauth_user)
        except AccountNotFoundError:
            return _redirect_signin_with_message("Account not found.")
        except (WorkSpaceNotFoundError, WorkSpaceNotAllowedCreateError):
            return _redirect_signin_with_message(
                "Workspace not found, please contact system admin to invite you to join in a workspace."
            )
        except SeatsLimitExceededError:
            return _redirect_signin_with_message("Licensed seats limit exceeded.")
        except AccountRegisterError as e:
            return _redirect_signin_with_message(e.description)

        if account.status == AccountStatus.BANNED:
            return _redirect_signin_with_message("Account is banned.")

        if account.status == AccountStatus.PENDING:
            account.status = AccountStatus.ACTIVE
            account.initialized_at = naive_utc_now()
            db.session.commit()

        try:
            TenantService.create_owner_tenant_if_not_exist(account, session=db.session())
        except Unauthorized:
            return _redirect_signin_with_message("Workspace not found.")
        except WorkSpaceNotAllowedCreateError:
            return _redirect_signin_with_message(
                "Workspace not found, please contact system admin to invite you to join in a workspace."
            )

        token = WebAppAuthService.login_external(account)
        target_url = _resolve_redirect_target(redirect_url)
        response = redirect(target_url)
        set_webapp_access_token_to_cookie(response, token)
        return _attach_exchanged_ticket_cookie(response, exchanged_ticket)

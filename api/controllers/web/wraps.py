from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from flask import request
from flask_restx import Resource
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from werkzeug.exceptions import BadRequest, NotFound, Unauthorized

from constants import HEADER_NAME_APP_CODE
from controllers.web.error import WebAppAuthAccessDeniedError, WebAppAuthRequiredError
from core.logging.context import set_identity_context
from extensions.ext_database import db
from libs.passport import PassportService
from libs.token import extract_webapp_passport
from models.model import App, EndUser, Site
from services.app_service import AppService
from services.webapp_auth_service import WebAppAccessMode, WebAppAuthService

from .error import SiteUnavailableError


def validate_jwt_token[**P, R](
    view: Callable[Concatenate[App, EndUser, P], R] | None = None,
) -> Callable[P, R] | Callable[[Callable[Concatenate[App, EndUser, P], R]], Callable[P, R]]:
    def decorator(view: Callable[Concatenate[App, EndUser, P], R]) -> Callable[P, R]:
        @wraps(view)
        def decorated(*args: P.args, **kwargs: P.kwargs) -> R:
            app_model, end_user = decode_jwt_token()
            set_identity_context(
                tenant_id=end_user.tenant_id,
                user_id=end_user.id,
                user_type=end_user.type or "end_user",
            )
            return view(app_model, end_user, *args, **kwargs)

        return decorated

    if view:
        return decorator(view)
    return decorator


def decode_jwt_token(app_code: str | None = None, user_id: str | None = None) -> tuple[App, EndUser]:
    if not app_code:
        # 不能用 str(header):缺头时 str(None) 会得到字面量 "None" 哨兵字符串。
        app_code = request.headers.get(HEADER_NAME_APP_CODE) or ""
    try:
        tk = extract_webapp_passport(app_code, request)
        if not tk:
            raise Unauthorized("App token is missing.")
        decoded = PassportService().verify(tk)
        app_code = str(decoded.get("app_code") or "")
        app_id = str(decoded.get("app_id") or "")
        with sessionmaker(db.engine, expire_on_commit=False).begin() as session:
            app_model = session.scalar(select(App).where(App.id == app_id))
            site = session.scalar(select(Site).where(Site.code == app_code))
            if not app_model:
                raise SiteUnavailableError()
            if not app_code or not site:
                raise BadRequest("Site URL is no longer valid.")
            if app_model.enable_site is False:
                raise BadRequest("Site is disabled.")
            end_user_id = decoded.get("end_user_id")
            end_user = session.scalar(select(EndUser).where(EndUser.id == end_user_id))
            if not end_user:
                raise NotFound()

            # Validate user_id against end_user's session_id if provided
            if user_id is not None and end_user.session_id != user_id:
                raise Unauthorized("Authentication has expired.")

        # webapp access 鉴权(本地化,决策 3/4):访问模式落 Site,权限落本地白名单。
        access_mode = WebAppAuthService.get_app_access_mode_by_id(app_id, session=db.session())
        app_web_auth_enabled = access_mode != WebAppAccessMode.PUBLIC

        _validate_webapp_token(decoded, app_web_auth_enabled)
        _validate_user_accessibility(decoded, app_code, app_web_auth_enabled, access_mode)

        return app_model, end_user
    except Unauthorized as e:
        if not app_code:
            raise Unauthorized("Please re-login to access the web app.")
        app_id = AppService.get_app_id_by_code(app_code, session=db.session())
        access_mode = WebAppAuthService.get_app_access_mode_by_id(app_id, session=db.session())
        if access_mode != WebAppAccessMode.PUBLIC:
            raise WebAppAuthRequiredError()

        raise Unauthorized(e.description)


def _validate_webapp_token(decoded, app_web_auth_enabled: bool):
    # 访问模式非公开时,passport 必须是 webapp 令牌(经登录令牌交换而来)。
    if app_web_auth_enabled:
        source = decoded.get("token_source")
        if not source or source != "webapp":
            raise WebAppAuthRequiredError()

    # 访问模式公开时,不允许使用 webapp 令牌(已过期或错误场景)。
    if not app_web_auth_enabled:
        source = decoded.get("token_source")
        if source and source == "webapp":
            raise Unauthorized("webapp token expired.")


def _validate_user_accessibility(
    decoded,
    app_code,
    app_web_auth_enabled: bool,
    access_mode: str,
):
    if not app_web_auth_enabled:
        return

    # Check if the user is allowed to access the web app
    user_id = decoded.get("user_id")
    if not user_id:
        raise WebAppAuthRequiredError()

    if WebAppAuthService.is_app_require_permission_check(access_mode=access_mode, session=db.session()):
        app_id = AppService.get_app_id_by_code(app_code, session=db.session())
        if not WebAppAuthService.is_user_allowed_to_access_webapp(user_id, app_id, access_mode, session=db.session()):
            raise WebAppAuthAccessDeniedError()

    auth_type = decoded.get("auth_type")
    granted_at = decoded.get("granted_at")
    if not auth_type:
        raise WebAppAuthAccessDeniedError("Missing auth_type in the token.")
    if not granted_at:
        raise WebAppAuthAccessDeniedError("Missing granted_at in the token.")


class WebApiResource(Resource):
    method_decorators = [validate_jwt_token]

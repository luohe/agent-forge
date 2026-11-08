import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from werkzeug.exceptions import NotFound, Unauthorized

from configs import dify_config
from constants import HEADER_NAME_APP_CODE
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from controllers.web import web_ns
from controllers.web.error import SiteUnavailableError, WebAppAuthAccessDeniedError, WebAppAuthRequiredError
from extensions.ext_database import db
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.passport import PassportService
from libs.token import extract_webapp_access_token
from models.enums import EndUserType
from models.model import App, EndUser, Site
from services.webapp_auth_service import WebAppAuthService, WebAppAuthType


class PassportQuery(BaseModel):
    user_id: str | None = Field(default=None, description="End user session ID")


register_schema_models(web_ns, PassportQuery)


class PassportAccessTokenResponse(ResponseModel):
    access_token: str


register_response_schema_models(web_ns, PassportAccessTokenResponse)


@web_ns.route("/passport")
class PassportResource(Resource):
    """Base resource for passport."""

    @web_ns.doc("get_passport")
    @web_ns.doc(description="Get authentication passport for web application access")
    @web_ns.doc(params=query_params_from_model(PassportQuery))
    @web_ns.doc(
        responses={
            200: "Passport retrieved successfully",
            401: "Unauthorized - missing app code or invalid authentication",
            404: "Application or user not found",
        }
    )
    @web_ns.response(200, "Passport retrieved successfully", web_ns.models[PassportAccessTokenResponse.__name__])
    def get(self):
        app_code = request.headers.get(HEADER_NAME_APP_CODE)
        user_id = request.args.get("user_id")
        access_token = extract_webapp_access_token(request)
        if app_code is None:
            raise Unauthorized("X-App-Code header is missing.")

        # 访问模式非公开时,校验 webapp 登录令牌并换取 webapp passport(本地化,决策 3/4)。
        app_auth_type = WebAppAuthService.get_app_auth_type(app_code=app_code, session=db.session())
        if app_auth_type != WebAppAuthType.PUBLIC:
            enterprise_user_decoded = decode_enterprise_webapp_user_id(access_token)
            if not enterprise_user_decoded:
                raise WebAppAuthRequiredError()
            return dump_response(
                PassportAccessTokenResponse,
                exchange_token_for_existing_web_user(
                    app_code=app_code, enterprise_user_decoded=enterprise_user_decoded, auth_type=app_auth_type
                ),
            )

        # get site from db and check if it is normal
        site = db.session.scalar(select(Site).where(Site.code == app_code, Site.status == "normal"))
        if not site:
            raise SiteUnavailableError()
        # get app from db and check if it is normal and enable_site
        app_model = db.session.scalar(select(App).where(App.id == site.app_id))
        if not app_model or app_model.status != "normal" or not app_model.enable_site:
            raise SiteUnavailableError()

        if user_id:
            end_user = db.session.scalar(
                select(EndUser).where(EndUser.app_id == app_model.id, EndUser.session_id == user_id)
            )

            if end_user:
                pass
            else:
                end_user = EndUser(
                    tenant_id=app_model.tenant_id,
                    app_id=app_model.id,
                    type=EndUserType.BROWSER,
                    is_anonymous=True,
                    session_id=user_id,
                )
                db.session.add(end_user)
                db.session.commit()
        else:
            end_user = EndUser(
                tenant_id=app_model.tenant_id,
                app_id=app_model.id,
                type=EndUserType.BROWSER,
                is_anonymous=True,
                session_id=generate_session_id(),
            )
            db.session.add(end_user)
            db.session.commit()

        payload = {
            "iss": site.app_id,
            "sub": "Web API Passport",
            "app_id": site.app_id,
            "app_code": app_code,
            "end_user_id": end_user.id,
        }

        tk = PassportService().issue(payload)

        return dump_response(PassportAccessTokenResponse, {"access_token": tk})


def decode_enterprise_webapp_user_id(jwt_token: str | None) -> dict[str, Any] | None:
    """
    Decode the webapp login token (issued by WebAppAuthService.login / login_external).
    """
    if not jwt_token:
        return None

    decoded: dict[str, Any] = PassportService().verify(jwt_token)
    source = decoded.get("token_source")
    if not source or source != "webapp_login_token":
        raise Unauthorized("Invalid token source. Expected 'webapp_login_token'.")
    return decoded


def exchange_token_for_existing_web_user(
    app_code: str, enterprise_user_decoded: dict[str, Any], auth_type: WebAppAuthType
):
    """
    Exchange a login token for a web app passport bound to an EndUser session.
    """
    user_id = enterprise_user_decoded.get("user_id")
    end_user_id = enterprise_user_decoded.get("end_user_id")
    session_id = enterprise_user_decoded.get("session_id")
    user_auth_type = enterprise_user_decoded.get("auth_type")
    exchanged_token_expires_unix = enterprise_user_decoded.get("exp")

    if not user_auth_type:
        raise Unauthorized("Missing auth_type in the token.")

    site = db.session.scalar(select(Site).where(Site.code == app_code, Site.status == "normal"))
    if not site:
        raise NotFound()

    app_model = db.session.scalar(select(App).where(App.id == site.app_id))
    if not app_model or app_model.status != "normal" or not app_model.enable_site:
        raise NotFound()

    # PUBLIC 在 get() 路由层提前分流(匿名老链路),不会走到这里,无需 case。
    match auth_type:
        case WebAppAuthType.EXTERNAL:
            if user_auth_type != "external":
                raise WebAppAuthRequiredError("Please login as external user.")
        case WebAppAuthType.INTERNAL:
            # 两态归一:平台只开放 JD SSO(登录令牌恒为 external),private/private_all
            # 的真正门禁是下面的白名单/全员校验,而不是 internal|external 字样。
            if user_auth_type not in ("internal", "external"):
                raise WebAppAuthRequiredError("Please login as internal user.")
        case WebAppAuthType.PUBLIC:
            # 不可达:PUBLIC 在 get() 路由层提前分流,走到这里说明调用链被改动。
            raise Unauthorized("Public apps must use the anonymous passport path.")

    if not user_id:
        raise Unauthorized("Missing user_id in the token.")

    # 权限预检(决策 4):发 passport 前就拒掉无权限用户,返回 web_app_access_denied。
    # 否则用户拿到 passport 后每个 API 才 403,门禁链路表现为死循环而非明确的「无权限」。
    if auth_type == WebAppAuthType.INTERNAL and not WebAppAuthService.is_user_allowed_to_access_webapp(
        user_id,
        app_model.id,
        WebAppAuthService.get_app_access_mode_by_id(app_model.id, session=db.session()),
        session=db.session(),
    ):
        raise WebAppAuthAccessDeniedError()

    end_user = None
    if end_user_id:
        end_user = db.session.scalar(select(EndUser).where(EndUser.id == end_user_id))
    elif session_id:
        end_user = db.session.scalar(
            select(EndUser).where(
                EndUser.session_id == session_id,
                EndUser.tenant_id == app_model.tenant_id,
                EndUser.app_id == app_model.id,
            )
        )
    if not end_user:
        if not session_id:
            raise NotFound("Missing session_id for existing web user.")
        end_user = EndUser(
            tenant_id=app_model.tenant_id,
            app_id=app_model.id,
            type=EndUserType.BROWSER,
            is_anonymous=True,
            session_id=session_id,
        )
        db.session.add(end_user)
        db.session.commit()

    exp = int((datetime.now(UTC) + timedelta(minutes=dify_config.ACCESS_TOKEN_EXPIRE_MINUTES)).timestamp())
    if exchanged_token_expires_unix:
        exp = int(exchanged_token_expires_unix)

    payload = {
        "iss": site.id,
        "sub": "Web API Passport",
        "app_id": site.app_id,
        "app_code": site.code,
        "user_id": user_id,
        "end_user_id": end_user.id,
        "auth_type": user_auth_type,
        "granted_at": int(datetime.now(UTC).timestamp()),
        "token_source": "webapp",
        "exp": exp,
    }
    token: str = PassportService().issue(payload)
    return {"access_token": token}


def generate_session_id():
    """
    Generate a unique session ID.
    """
    while True:
        session_id = str(uuid.uuid4())
        existing_count = db.session.scalar(
            select(func.count()).select_from(EndUser).where(EndUser.session_id == session_id)
        )
        if existing_count == 0:
            return session_id

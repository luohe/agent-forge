from collections.abc import Callable
from functools import wraps
from typing import Concatenate

from flask import request
from flask_restx import Resource
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from werkzeug.exceptions import BadRequest, NotFound, Unauthorized

from constants import HEADER_NAME_APP_CODE
from core.logging.context import set_identity_context
from extensions.ext_database import db
from libs.passport import PassportService
from libs.token import extract_webapp_passport
from models.model import App, EndUser, Site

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
        app_code = str(request.headers.get(HEADER_NAME_APP_CODE))
    tk = extract_webapp_passport(app_code, request)
    if not tk:
        raise Unauthorized("App token is missing.")
    decoded = PassportService().verify(tk)
    app_code = decoded.get("app_code")
    app_id = decoded.get("app_id")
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

    return app_model, end_user


class WebApiResource(Resource):
    method_decorators = [validate_jwt_token]

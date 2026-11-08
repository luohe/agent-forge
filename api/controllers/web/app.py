import logging
from typing import Any, cast

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ConfigDict, Field

from controllers.common import fields
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from core.app.app_config.common.parameters_mapping import get_parameters_from_feature_dict
from extensions.ext_database import db
from models.model import App, EndUser, load_annotation_reply_config
from services.app_service import AppService
from services.webapp_auth_service import WebAppAuthService

from . import web_ns
from .error import AppUnavailableError
from .wraps import WebApiResource

logger = logging.getLogger(__name__)


class AppAccessModeQuery(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    app_id: str | None = Field(default=None, alias="appId", description="Application ID")
    app_code: str | None = Field(default=None, alias="appCode", description="Application code")


class AppMetaResponse(BaseModel):
    tool_icons: dict[str, Any] = Field(
        default_factory=dict,
        description="Tool icon metadata keyed by tool name",
    )


register_schema_models(web_ns, AppAccessModeQuery)
register_response_schema_models(
    web_ns,
    fields.Parameters,
    AppMetaResponse,
    fields.AccessModeResponse,
)


@web_ns.route("/parameters")
class AppParameterApi(WebApiResource):
    """Resource for app variables."""

    @web_ns.doc("Get App Parameters")
    @web_ns.doc(description="Retrieve the parameters for a specific app.")
    @web_ns.response(200, "Success", web_ns.models[fields.Parameters.__name__])
    def get(self, app_model: App, end_user: EndUser):
        """Retrieve app parameters."""
        session = db.session()
        app_model_config = app_model.app_model_config_with_session(session=session)
        if app_model_config is None:
            raise AppUnavailableError()

        annotation_reply = load_annotation_reply_config(session, app_model.id)
        features_dict: dict[str, Any] = cast(
            dict[str, Any],
            app_model_config.to_dict(annotation_reply=annotation_reply),
        )
        user_input_form = features_dict.get("user_input_form", [])

        parameters = get_parameters_from_feature_dict(features_dict=features_dict, user_input_form=user_input_form)
        return fields.Parameters.model_validate(parameters).model_dump(mode="json")


@web_ns.route("/meta")
class AppMeta(WebApiResource):
    @web_ns.doc("Get App Meta")
    @web_ns.doc(description="Retrieve the metadata for a specific app.")
    @web_ns.response(200, "Success", web_ns.models[AppMetaResponse.__name__])
    def get(self, app_model: App, end_user: EndUser):
        """Get app meta."""
        return AppService().get_app_meta(app_model, session=db.session())


@web_ns.route("/webapp/access-mode")
class AppAccessMode(Resource):
    @web_ns.doc("Get App Access Mode")
    @web_ns.doc(description="Retrieve the access mode for a web application (public or restricted).")
    @web_ns.doc(params=query_params_from_model(AppAccessModeQuery))
    @web_ns.doc(
        responses={
            200: "Success",
            400: "Bad Request",
            500: "Internal Server Error",
        }
    )
    @web_ns.response(200, "Success", web_ns.models[fields.AccessModeResponse.__name__])
    def get(self):
        args = AppAccessModeQuery.model_validate(request.args.to_dict())

        app_id = args.app_id
        if args.app_code:
            app_id = AppService.get_app_id_by_code(args.app_code, session=db.session())

        if not app_id:
            raise ValueError("appId or appCode must be provided")

        access_mode = WebAppAuthService.get_app_access_mode_by_id(app_id, session=db.session())
        return fields.AccessModeResponse.model_validate({"accessMode": access_mode}).model_dump(mode="json")

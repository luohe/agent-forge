"""WebApp 访问控制白名单 — thin Flask adapter(本地化,决策 4)。

仅承载私有(`private`)模式下的指定成员白名单的查询 / 全量替换 / 候选检索。
数据落本地表 ``webapp_access_controls``,候选来源为 app 所在租户的成员(仅 account 维度,
不再还原企业插件的组(group)维度)。

业务边界(租户归属、候选过滤)在本文件的薄 Service 段完成;controller 只做传输 +
响应格式化,与 :mod:`controllers.console.app.site` 的 access_mode / enable_sso 写径配套。
"""

from http import HTTPStatus

from flask_restx import Resource
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from werkzeug.exceptions import NotFound

from controllers.common.fields import SimpleResultResponse
from controllers.common.schema import query_params_from_model, register_response_schema_models, register_schema_models
from controllers.console import console_ns
from controllers.console.app.wraps import agent_manage_required_for_agent_app, get_app_model
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    rbac_permission_required,
    setup_required,
    with_current_user,
)
from extensions.ext_database import db
from fields.base import ResponseModel
from libs.helper import dump_response
from libs.login import login_required
from models import WebAppAccessControl
from models.account import Account
from models.model import App
from services.account_service import TenantService


class WebAppAccessMember(ResponseModel):
    id: str
    name: str
    email: str
    avatar: str | None = None


class WebAppAccessMemberListResponse(ResponseModel):
    members: list[WebAppAccessMember]


class WebAppAccessControlUpdatePayload(BaseModel):
    account_ids: list[str] = Field(default_factory=list, description="Whitelisted account ids")


class WebAppAccessCandidatesQuery(BaseModel):
    keyword: str | None = Field(default=None, description="Match account name or email")


register_schema_models(console_ns, WebAppAccessControlUpdatePayload, WebAppAccessCandidatesQuery)
register_response_schema_models(
    console_ns,
    WebAppAccessMember,
    WebAppAccessMemberListResponse,
    SimpleResultResponse,
)


def _serialize(account: Account) -> dict[str, str | None]:
    return {
        "id": account.id,
        "name": account.name,
        "email": account.email,
        "avatar": account.avatar,
    }


@console_ns.route("/apps/<uuid:app_id>/webapp-access-control")
class WebAppAccessControlApi(Resource):
    @console_ns.doc("get_webapp_access_control")
    @console_ns.doc(description="List whitelisted accounts for a private web app")
    @console_ns.response(HTTPStatus.OK, "Success", console_ns.models[WebAppAccessMemberListResponse.__name__])
    @setup_required
    @login_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_RELEASE_AND_VERSION)
    @agent_manage_required_for_agent_app
    @account_initialization_required
    @with_current_user
    @get_app_model
    def get(self, current_user: Account, app_model: App):
        stmt = (
            select(Account)
            .select_from(WebAppAccessControl)
            .join(Account, WebAppAccessControl.account_id == Account.id)
            .where(WebAppAccessControl.app_id == app_model.id)
            .order_by(WebAppAccessControl.created_at.asc())
        )
        accounts = db.session.scalars(stmt).all()
        return dump_response(WebAppAccessMemberListResponse, {"members": [_serialize(a) for a in accounts]})

    @console_ns.doc("update_webapp_access_control")
    @console_ns.doc(description="Replace the whitelist of a private web app")
    @console_ns.expect(console_ns.models[WebAppAccessControlUpdatePayload.__name__])
    @console_ns.response(HTTPStatus.OK, "Success", console_ns.models[SimpleResultResponse.__name__])
    @setup_required
    @login_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_RELEASE_AND_VERSION)
    @agent_manage_required_for_agent_app
    @account_initialization_required
    @with_current_user
    @get_app_model
    def put(self, current_user: Account, app_model: App):
        payload = WebAppAccessControlUpdatePayload.model_validate(console_ns.payload or {})

        # 候选边界:白名单账号必须属于 app 所在租户(同 APP 内强识别约束)。
        tenant_member_ids = _tenant_member_ids(app_model.tenant_id, db.session())
        valid_ids = [account_id for account_id in payload.account_ids if account_id in tenant_member_ids]

        db.session.execute(delete(WebAppAccessControl).where(WebAppAccessControl.app_id == app_model.id))
        for account_id in valid_ids:
            db.session.add(
                WebAppAccessControl(
                    app_id=app_model.id,
                    account_id=account_id,
                    created_by=current_user.id,
                )
            )
        db.session.commit()

        return SimpleResultResponse(result="success").model_dump(mode="json")


@console_ns.route("/apps/<uuid:app_id>/webapp-access-control/candidates")
class WebAppAccessControlCandidatesApi(Resource):
    @console_ns.doc("get_webapp_access_control_candidates")
    @console_ns.doc(description="Search tenant members as whitelist candidates")
    @console_ns.doc(params=query_params_from_model(WebAppAccessCandidatesQuery))
    @console_ns.response(HTTPStatus.OK, "Success", console_ns.models[WebAppAccessMemberListResponse.__name__])
    @setup_required
    @login_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_RELEASE_AND_VERSION)
    @agent_manage_required_for_agent_app
    @account_initialization_required
    @with_current_user
    @get_app_model
    def get(self, current_user: Account, app_model: App):
        from flask import request

        args = WebAppAccessCandidatesQuery.model_validate(request.args.to_dict(flat=True))

        from models.account import Tenant

        tenant = db.session.get(Tenant, app_model.tenant_id)
        if not tenant:
            raise NotFound("Tenant not found.")

        members = TenantService.get_tenant_members(tenant, session=db.session())
        keyword = (args.keyword or "").strip().lower()
        if keyword:
            members = [m for m in members if keyword in (m.name or "").lower() or keyword in (m.email or "").lower()]
        return dump_response(WebAppAccessMemberListResponse, {"members": [_serialize(m) for m in members]})


def _tenant_member_ids(tenant_id: str, session) -> set[str]:
    from models.account import TenantAccountJoin

    stmt = select(TenantAccountJoin.account_id).where(TenantAccountJoin.tenant_id == tenant_id)
    return set(session.scalars(stmt).all())

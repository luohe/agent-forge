from datetime import datetime
from uuid import UUID

import flask_restx
from flask import request
from flask_restx import Resource
from flask_restx._http import HTTPStatus
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from werkzeug.exceptions import Forbidden

from configs import dify_config
from controllers.common.schema import register_response_schema_models, register_schema_models
from controllers.common.session import with_session
from controllers.console.app.wraps import agent_manage_required_for_agent_app
from fields.base import ResponseModel
from libs.helper import dump_response, to_timestamp
from libs.login import current_account_with_tenant, login_required
from models import Account
from models.dataset import Dataset
from models.enums import ApiTokenType
from models.model import ApiToken, App
from services.api_token_service import ApiTokenCache

from . import console_ns
from .wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    edit_permission_required,
    rbac_permission_required,
    setup_required,
    with_current_tenant_id,
    with_current_user,
)


class ApiKeyItem(ResponseModel):
    id: str
    type: str
    token: str
    name: str | None = None
    last_used_at: int | None = None
    created_at: int | None = None

    @field_validator("last_used_at", "created_at", mode="before")
    @classmethod
    def _normalize_timestamp(cls, value: datetime | int | None) -> int | None:
        return to_timestamp(value)


class ApiKeyCreatePayload(BaseModel):
    """POST /apps/<id>/api-keys body (v3, TRD §3.4)。

    旧 UI 不带 body 或传 ``{}`` → ``type`` 默认 ``'app'``,行为兼容。
    `olb-` 与 `app-` 在同一资源模型下按 type 分区配额与展示。
    """

    model_config = ConfigDict(extra="forbid")

    type: str = Field(default="app")
    name: str | None = Field(default=None, min_length=1, max_length=255)


class ApiKeyList(ResponseModel):
    data: list[ApiKeyItem]


register_schema_models(console_ns, ApiKeyCreatePayload)
register_response_schema_models(console_ns, ApiKeyItem, ApiKeyList)


def _mask_olb_token(token: str, type_: str) -> str:
    """olb- 类型 GET 时一次性显示原则 (决策 1):``olb-****XXXX``,仅后 4 位可读。

    POST 响应不 mask(创建当下完整展示),其余列表路径均走本函数。
    """
    if type_ == ApiTokenType.OFFLINE_LOGIN_BINDING and token.startswith("olb-"):
        return token[:4] + "****" + token[-4:]
    return token


def _get_resource(resource_id, tenant_id, resource_model, *, session: Session):
    resource = session.execute(
        select(resource_model).filter_by(id=resource_id, tenant_id=tenant_id)
    ).scalar_one_or_none()

    if resource is None:
        flask_restx.abort(HTTPStatus.NOT_FOUND, message=f"{resource_model.__name__} not found.")

    return resource


class BaseApiKeyListResource(Resource):
    method_decorators = [account_initialization_required, login_required, setup_required]

    resource_type: ApiTokenType | None = None
    resource_model: type | None = None
    resource_id_field: str | None = None
    token_prefix: str | None = None
    max_keys = 10

    def _key_types(self) -> list[ApiTokenType]:
        """delete 覆盖的 token 类型集合 (App 侧返回 [app, offline_login_binding])。

        GET 面不再共用本集合:列表按 ``list_type`` 精确过滤,见 ``_get_api_key_list``。
        """
        assert self.resource_type is not None, "resource_type must be set"
        return [self.resource_type]

    @with_session(write=False)
    def get(self, session: Session, resource_id: str, current_tenant_id: str) -> dict[str, object]:
        return dump_response(
            ApiKeyList,
            self._get_api_key_list(resource_id, current_tenant_id, session=session),
        )

    def _get_api_key_list(
        self,
        resource_id: str,
        current_tenant_id: str,
        *,
        session: Session,
        list_type: ApiTokenType | None = None,
    ) -> ApiKeyList:
        """``list_type`` 给定则精确过滤该类型,否则用 ``_key_types()`` 全量。"""
        assert self.resource_id_field is not None, "resource_id_field must be set"

        _get_resource(resource_id, current_tenant_id, self.resource_model, session=session)
        key_types = [list_type] if list_type is not None else self._key_types()
        keys = session.scalars(
            select(ApiToken).where(
                ApiToken.type.in_(key_types), getattr(ApiToken, self.resource_id_field) == resource_id
            )
        ).all()
        return ApiKeyList.model_validate({"data": keys}, from_attributes=True)

    @edit_permission_required
    @with_session
    def post(self, session: Session, resource_id: str, current_tenant_id: str) -> tuple[dict[str, object], int]:
        return dump_response(
            ApiKeyItem,
            self._create_api_key(resource_id, current_tenant_id, session=session),
        ), 201

    def _count_keys(self, resource_id: str, *, creation_type: ApiTokenType, session: Session) -> int:
        assert self.resource_id_field is not None, "resource_id_field must be set"
        return (
            session.scalar(
                select(func.count(ApiToken.id)).where(
                    ApiToken.type == creation_type, getattr(ApiToken, self.resource_id_field) == resource_id
                )
            )
            or 0
        )

    def _create_api_key(self, resource_id: str, current_tenant_id: str, *, session: Session) -> ApiToken:
        assert self.resource_id_field is not None, "resource_id_field must be set"
        assert self.resource_type is not None, "resource_type must be set"
        _get_resource(resource_id, current_tenant_id, self.resource_model, session=session)

        if self._count_keys(resource_id, creation_type=self.resource_type, session=session) >= self.max_keys:
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message=f"Cannot create more than {self.max_keys} API keys for this resource type.",
                custom="max_keys_exceeded",
            )

        key = ApiToken.generate_api_key(self.token_prefix or "", 24, session=session)
        api_token = ApiToken()
        setattr(api_token, self.resource_id_field, resource_id)
        api_token.tenant_id = current_tenant_id
        api_token.token = key
        api_token.type = self.resource_type
        session.add(api_token)
        session.commit()
        return api_token


class BaseApiKeyResource(Resource):
    method_decorators = [account_initialization_required, login_required, setup_required]

    resource_type: ApiTokenType | None = None
    resource_model: type | None = None
    resource_id_field: str | None = None

    def _key_types(self) -> list[ApiTokenType]:
        """允许经本资源路由删除的 token 类型集合 (AppApp 侧包含 olb-)。"""
        assert self.resource_type is not None, "resource_type must be set"
        return [self.resource_type]

    @with_session
    def delete(
        self,
        session: Session,
        resource_id: str,
        api_key_id: str,
        current_tenant_id: str,
        current_user: Account,
    ) -> tuple[str, int]:
        self._delete_api_key(resource_id, api_key_id, current_tenant_id, current_user, session=session)
        return "", 204

    def _delete_api_key(
        self,
        resource_id: str,
        api_key_id: str,
        current_tenant_id: str,
        current_user: Account,
        *,
        session: Session,
    ) -> None:
        assert self.resource_id_field is not None, "resource_id_field must be set"
        _get_resource(resource_id, current_tenant_id, self.resource_model, session=session)

        if not dify_config.RBAC_ENABLED and not current_user.is_admin_or_owner:
            raise Forbidden()

        key = session.scalar(
            select(ApiToken)
            .where(
                getattr(ApiToken, self.resource_id_field) == resource_id,
                ApiToken.type.in_(self._key_types()),
                ApiToken.id == api_key_id,
            )
            .limit(1)
        )

        if key is None:
            flask_restx.abort(HTTPStatus.NOT_FOUND, message="API key not found")

        # Invalidate cache before deleting from database
        # Type assertion: key is guaranteed to be non-None here because abort() raises
        assert key is not None  # nosec - for type checker only
        ApiTokenCache.delete(key.token, key.type)

        session.execute(delete(ApiToken).where(ApiToken.id == api_key_id))
        session.commit()


# per-type 上限 (决策 10): olb- 上限 2,其余维持基类默认 10
_APP_MAX_KEYS_BY_TYPE: dict[ApiTokenType, int] = {
    ApiTokenType.APP: 10,
    ApiTokenType.OFFLINE_LOGIN_BINDING: 2,
}


@console_ns.route("/apps/<uuid:resource_id>/api-keys")
class AppApiKeyListResource(BaseApiKeyListResource):
    @console_ns.doc("get_app_api_keys")
    @console_ns.doc(description="Get API keys for an app, optionally filtered by token type")
    @console_ns.doc(
        params={
            "resource_id": "App ID",
            "type": (
                "Token type filter: 'app' (default, app- service keys) or 'offline_login_binding' (olb- remote keys)"
            ),
        }
    )
    @console_ns.response(200, "API keys retrieved successfully", console_ns.models[ApiKeyList.__name__])
    @console_ns.response(400, "Unknown or unsupported token type filter")
    @with_current_tenant_id
    @agent_manage_required_for_agent_app
    @with_session(write=False)
    def get(self, session: Session, current_tenant_id: str, resource_id: UUID) -> dict[str, object]:
        """Get API keys for an app (v3.5: ``?type=`` 过滤)。

        默认只 ``app-``(API Key 弹窗);``?type=offline_login_binding`` 只
        ``olb-``(远程通路弹窗)。两套密钥在 GET 面分区,DELETE 仍同时覆盖 (决策 5)。
        """
        raw_type = (request.args.get("type") or ApiTokenType.APP.value).strip()
        try:
            list_type = ApiTokenType(raw_type)
        except ValueError:
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message=f"Unknown API key type: {raw_type}",
                custom="invalid_param",
            )
        if list_type not in (ApiTokenType.APP, ApiTokenType.OFFLINE_LOGIN_BINDING):
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message=f"Unsupported type filter for app API keys: {raw_type}",
                custom="invalid_param",
            )
        return dump_response(
            ApiKeyList,
            self._get_api_key_list(str(resource_id), current_tenant_id, list_type=list_type, session=session),
        )

    @console_ns.doc("create_app_api_key")
    @console_ns.doc(description="Create a new API key for an app")
    @console_ns.doc(params={"resource_id": "App ID"})
    @console_ns.expect(console_ns.models[ApiKeyCreatePayload.__name__])
    @console_ns.response(201, "API key created successfully", console_ns.models[ApiKeyItem.__name__])
    @console_ns.response(400, "Maximum keys exceeded")
    @with_current_tenant_id
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_RELEASE_AND_VERSION)
    @agent_manage_required_for_agent_app
    @with_session
    def post(self, session: Session, current_tenant_id: str, resource_id: UUID) -> tuple[dict[str, object], int]:
        """Create a new API key for an app (v3 支持 type='offline_login_binding' 颁发 olb- 前缀密钥)"""
        payload = ApiKeyCreatePayload.model_validate(console_ns.payload or {})
        return dump_response(
            ApiKeyItem,
            self._create_api_key_typed(str(resource_id), current_tenant_id, payload=payload, session=session),
        ), 201

    resource_type = ApiTokenType.APP
    resource_model = App
    resource_id_field = "app_id"
    token_prefix = "app-"

    def _key_types(self) -> list[ApiTokenType]:
        # DELETE 同时覆盖 app- 与 olb- (决策 5: 删完 olb-=关闭远程通路);
        # GET 面用 ?type= 分区,本集合只对 DELETE 生效。
        return [ApiTokenType.APP, ApiTokenType.OFFLINE_LOGIN_BINDING]

    def _get_api_key_list(
        self,
        resource_id: str,
        current_tenant_id: str,
        *,
        session: Session,
        list_type: ApiTokenType | None = None,
    ) -> ApiKeyList:
        """GET 面默认只 app-,?type=offline_login_binding 只 olb-;olb- token mask 后 4 位 (决策 1)。"""
        result = super()._get_api_key_list(resource_id, current_tenant_id, session=session, list_type=list_type)
        for item in result.data:
            item.token = _mask_olb_token(item.token, item.type)
        return result

    def _create_api_key_typed(
        self, resource_id: str, current_tenant_id: str, *, payload: ApiKeyCreatePayload, session: Session
    ) -> ApiToken:
        """v3 POST: 按 payload.type 分流 token 前缀/上限/默认命名,总落 created_by。"""
        assert self.resource_id_field is not None, "resource_id_field must be set"
        _get_resource(resource_id, current_tenant_id, self.resource_model, session=session)

        try:
            creation_type = ApiTokenType(payload.type)
        except ValueError:
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message=f"Unknown API key type: {payload.type}",
                custom="invalid_param",
            )
        if creation_type == ApiTokenType.DATASET:
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message="Dataset API keys must be created via the dataset endpoint.",
                custom="invalid_param",
            )

        max_keys = _APP_MAX_KEYS_BY_TYPE.get(creation_type, self.max_keys)
        if self._count_keys(resource_id, creation_type=creation_type, session=session) >= max_keys:
            flask_restx.abort(
                HTTPStatus.BAD_REQUEST,
                message=f"Cannot create more than {max_keys} API keys for this resource type.",
                custom="max_keys_exceeded",
            )

        token_prefix = "olb-" if creation_type == ApiTokenType.OFFLINE_LOGIN_BINDING else (self.token_prefix or "")
        key = ApiToken.generate_api_key(token_prefix, 24, session=session)
        api_token = ApiToken()
        setattr(api_token, self.resource_id_field, resource_id)
        api_token.tenant_id = current_tenant_id
        api_token.token = key
        api_token.type = creation_type
        # 决策 11: created_by 总落当前用户,service API 远程端点按此链路过 operator 检查
        account, _ = current_account_with_tenant()
        api_token.created_by = str(account.id)
        # 决策 10: olb- 类型 name 可省略,后端自动命名 key-{N}(N=现存 olb- 数量+1)
        if payload.name is not None:
            api_token.name = payload.name
        elif creation_type == ApiTokenType.OFFLINE_LOGIN_BINDING:
            next_index = self._count_keys(resource_id, creation_type=creation_type, session=session) + 1
            api_token.name = f"key-{next_index}"
        session.add(api_token)
        session.commit()
        return api_token


@console_ns.route("/apps/<uuid:resource_id>/api-keys/<uuid:api_key_id>")
class AppApiKeyResource(BaseApiKeyResource):
    @console_ns.doc("delete_app_api_key")
    @console_ns.doc(description="Delete an API key for an app")
    @console_ns.doc(params={"resource_id": "App ID", "api_key_id": "API key ID"})
    @console_ns.response(204, "API key deleted successfully")
    @with_current_user
    @with_current_tenant_id
    @rbac_permission_required(RBACResourceScope.APP, RBACPermission.APP_RELEASE_AND_VERSION)
    @agent_manage_required_for_agent_app
    @with_session
    def delete(
        self,
        session: Session,
        current_tenant_id: str,
        current_user: Account,
        resource_id: UUID,
        api_key_id: UUID,
    ) -> tuple[str, int]:
        """Delete an API key for an app"""
        self._delete_api_key(
            str(resource_id),
            str(api_key_id),
            current_tenant_id,
            current_user,
            session=session,
        )
        return "", 204

    resource_type = ApiTokenType.APP
    resource_model = App
    resource_id_field = "app_id"

    def _key_types(self) -> list[ApiTokenType]:
        # 与 list 资源对齐:App 侧允许删除 app- 与 olb- (决策 5 关闭远程通路的路径)
        return [ApiTokenType.APP, ApiTokenType.OFFLINE_LOGIN_BINDING]


@console_ns.route("/datasets/<uuid:resource_id>/api-keys")
class DatasetApiKeyListResource(BaseApiKeyListResource):
    @console_ns.doc("get_dataset_api_keys")
    @console_ns.doc(description="Get all API keys for a dataset")
    @console_ns.doc(params={"resource_id": "Dataset ID"})
    @console_ns.response(200, "API keys retrieved successfully", console_ns.models[ApiKeyList.__name__])
    @with_current_tenant_id
    @with_session(write=False)
    def get(self, session: Session, current_tenant_id: str, resource_id: UUID) -> dict[str, object]:
        """Get all API keys for a dataset"""
        return dump_response(
            ApiKeyList,
            self._get_api_key_list(str(resource_id), current_tenant_id, session=session),
        )

    @console_ns.doc("create_dataset_api_key")
    @console_ns.doc(description="Create a new API key for a dataset")
    @console_ns.doc(params={"resource_id": "Dataset ID"})
    @console_ns.response(201, "API key created successfully", console_ns.models[ApiKeyItem.__name__])
    @console_ns.response(400, "Maximum keys exceeded")
    @with_current_tenant_id
    @edit_permission_required
    @rbac_permission_required(RBACResourceScope.DATASET, RBACPermission.DATASET_API_KEY_MANAGE)
    @with_session
    def post(self, session: Session, current_tenant_id: str, resource_id: UUID) -> tuple[dict[str, object], int]:
        """Create a new API key for a dataset"""
        return dump_response(
            ApiKeyItem,
            self._create_api_key(str(resource_id), current_tenant_id, session=session),
        ), 201

    resource_type = ApiTokenType.DATASET
    resource_model = Dataset
    resource_id_field = "dataset_id"
    token_prefix = "ds-"


@console_ns.route("/datasets/<uuid:resource_id>/api-keys/<uuid:api_key_id>")
class DatasetApiKeyResource(BaseApiKeyResource):
    @console_ns.doc("delete_dataset_api_key")
    @console_ns.doc(description="Delete an API key for a dataset")
    @console_ns.doc(params={"resource_id": "Dataset ID", "api_key_id": "API key ID"})
    @console_ns.response(204, "API key deleted successfully")
    @with_current_user
    @with_current_tenant_id
    @rbac_permission_required(RBACResourceScope.DATASET, RBACPermission.DATASET_API_KEY_MANAGE)
    @with_session
    def delete(
        self,
        session: Session,
        current_tenant_id: str,
        current_user: Account,
        resource_id: UUID,
        api_key_id: UUID,
    ) -> tuple[str, int]:
        """Delete an API key for a dataset"""
        self._delete_api_key(
            str(resource_id),
            str(api_key_id),
            current_tenant_id,
            current_user,
            session=session,
        )
        return "", 204

    resource_type = ApiTokenType.DATASET
    resource_model = Dataset
    resource_id_field = "dataset_id"

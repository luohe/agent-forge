"""独立模型配置库 console 管理 API（agent-model-config ADR-9，契约 §1-5、§7）。

契约文档：docs/action/需求开发/05-接口与数据契约/agent-model-config-api.md
- secret 值绝不出本模块：DTO 只暴露 has_api_key / extra_header_keys 形态信息；
- 错误协议：console 统一 {code, message, status}；HTTP 错误类的类名 snake_case 即 wire code
  （ExternalApi.handle_http_exception 约定），因此类名刻意不带 Error 后缀。
- 租户边界：tenant_id 一律取登录注入的 tenant_id；跨租户访问一律 404 资源隐藏。
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any

from flask import request
from flask_restx import Resource
from pydantic import BaseModel, ValidationError

from controllers.common.fields import SimpleResultResponse
from controllers.common.schema import (
    query_params_from_model,
    register_response_schema_models,
    register_schema_models,
)
from controllers.console import console_ns
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    is_admin_or_owner_required,
    rbac_permission_required,
    setup_required,
    with_current_tenant_id,
    with_current_user,
)
from core.db.session_factory import session_factory
from core.model_config.entities import ModelConfigCreatePayload, ModelConfigUpdatePayload
from core.tools.errors import ToolSSRFError
from fields.base import ResponseModel
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.errors.invoke import InvokeBadRequestError, InvokeError
from libs.exception import BaseHTTPException
from libs.login import login_required
from models import Account
from services import model_config_service as svc
from services.model_config_service import ModelConfigService

# ---------------------------------------------------------------------------
# 错误类：类名 snake_case = 契约稳定错误码（ExternalApi 约定）
# ---------------------------------------------------------------------------


class InvalidModelType(BaseHTTPException):
    error_code = "invalid_model_type"
    description = "Invalid model_type. Must be one of the 6 supported ModelType values."
    code = 400


class InvalidModelConfig(BaseHTTPException):
    error_code = "invalid_model_config"
    description = "Invalid model config payload."
    code = 400


class ModelConfigNotFound(BaseHTTPException):
    error_code = "model_config_not_found"
    description = "Model config not found."
    code = 404


class ModelConfigNameConflict(BaseHTTPException):
    error_code = "model_config_name_conflict"
    description = "A model config with the same name already exists in this workspace."
    code = 409


class ModelEndpointUnsafe(BaseHTTPException):
    error_code = "model_endpoint_unsafe"
    description = "The api_base endpoint failed SSRF validation."
    code = 422


class ModelProviderUnavailable(BaseHTTPException):
    error_code = "model_provider_unavailable"
    description = "The upstream model provider call failed."
    code = 502


# ---------------------------------------------------------------------------
# 请求 / 响应模型
# ---------------------------------------------------------------------------


class ParserListModelConfigs(BaseModel):
    model_type: str | None = None


class ModelConfigCreateRequest(BaseModel):
    """契约 §2 body。model_type 此处保持 str，由 controller 显式转枚举（非法值 → invalid_model_type）。"""

    name: str
    model_type: str
    litellm_provider: str
    model: str
    api_base: str | None = None
    api_key: str
    extra_headers: dict[str, str] | None = None
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None


class ModelConfigUpdateRequest(BaseModel):
    """契约 §4 body（全可选，至少 1 个字段——由 domain payload 的 model_validator 兜底）。"""

    name: str | None = None
    model_type: str | None = None
    litellm_provider: str | None = None
    model: str | None = None
    api_base: str | None = None
    api_key: str | None = None
    extra_headers: dict[str, str] | None = None
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None
    is_active: bool | None = None


class ModelConfigResponse(ResponseModel):
    """契约 DTO：secret 值（api_key / extra_headers 的值）绝不出 console。"""

    id: str
    name: str
    model_type: str
    litellm_provider: str
    model: str
    api_base: str | None = None
    has_api_key: bool
    extra_header_keys: list[str]
    default_model_parameters: dict[str, Any] | None = None
    model_info: dict[str, Any] | None = None
    is_active: bool
    created_at: int
    updated_at: int


class ModelConfigImportConfirmRequest(BaseModel):
    """契约 §8 confirm body。confirm != true 一律 400 invalid_model_config。"""

    confirm: bool = False


class AihubmixImportResultResponse(ResponseModel):
    """契约 §8 confirm 200。"""

    imported: int
    reused: int
    items: list[ModelConfigResponse]


register_schema_models(console_ns, ModelConfigCreateRequest, ModelConfigUpdateRequest, ModelConfigImportConfirmRequest)
register_response_schema_models(console_ns, ModelConfigResponse, AihubmixImportResultResponse)


# ---------------------------------------------------------------------------
# 解析与错误映射
# ---------------------------------------------------------------------------


def _to_model_type(raw: str | None) -> ModelType | None:
    """契约 wire 形态为下划线六值（前端 tab 键）；归一化到 graphon 连字符枚举。

    连字符形态（DTO 输出前的存储形态）与 graphon origin 名也容忍通过（ModelType 自带映射）。
    """
    if raw is None:
        return None
    try:
        return ModelType(raw.replace("_", "-"))
    except ValueError:
        raise InvalidModelType(f"model_type '{raw}' is not a supported ModelType.")


def _parse_create(raw: Any) -> ModelConfigCreatePayload:
    try:
        request_model = ModelConfigCreateRequest.model_validate(raw)
    except ValidationError as error:
        raise InvalidModelConfig(str(error)) from error
    model_type = _to_model_type(request_model.model_type)
    try:
        return ModelConfigCreatePayload(
            name=request_model.name,
            model_type=model_type,
            litellm_provider=request_model.litellm_provider,
            model=request_model.model,
            api_base=request_model.api_base,
            api_key=request_model.api_key,
            extra_headers=request_model.extra_headers or {},
            default_model_parameters=request_model.default_model_parameters,
            model_info=request_model.model_info,
        )
    except (ValidationError, ValueError) as error:
        raise InvalidModelConfig(str(error)) from error


def _parse_update(raw: Any) -> ModelConfigUpdatePayload:
    try:
        request_model = ModelConfigUpdateRequest.model_validate(raw)
    except ValidationError as error:
        raise InvalidModelConfig(str(error)) from error
    model_type = _to_model_type(request_model.model_type)
    try:
        return ModelConfigUpdatePayload(
            name=request_model.name,
            model_type=model_type,
            litellm_provider=request_model.litellm_provider,
            model=request_model.model,
            api_base=request_model.api_base,
            api_key=request_model.api_key,
            extra_headers=request_model.extra_headers,
            default_model_parameters=request_model.default_model_parameters,
            model_info=request_model.model_info,
            is_active=request_model.is_active,
        )
    except (ValidationError, ValueError) as error:
        raise InvalidModelConfig(str(error)) from error


@contextmanager
def _map_service_errors():
    """service 领域错误 → 契约 HTTP 错误。

    用 contextmanager 而非装饰器：单测以 unwrap() 直测 handler（绕过 RBAC 装饰链），
    映射必须留在 handler 本体内才在测试面里。
    """

    try:
        yield
    except svc.ModelConfigNotFoundError as error:
        raise ModelConfigNotFound(f"Model config not found: {error}") from error
    except svc.ModelConfigNameConflictError as error:
        raise ModelConfigNameConflict(f"Model config name conflict: {error}") from error
    except svc.ModelEndpointUnsafeError as error:
        raise ModelEndpointUnsafe(str(error)) from error


def _response(config_id_row_dto: dict[str, Any], status: int = 200):
    return ModelConfigResponse.model_validate(config_id_row_dto).model_dump(mode="json"), status


def _in_use_response(error: svc.ModelConfigInUseError) -> dict[str, Any]:
    """契约 409：响应附 references 引用清单（前端展示用），删除与身份字段改写共用。"""
    return {
        "code": "model_config_in_use",
        "message": "Model config is still referenced; delete is blocked and identity fields are immutable.",
        "status": 409,
        "references": error.references,
    }


# ---------------------------------------------------------------------------
# 端点（契约 §1-8）
# ---------------------------------------------------------------------------

_RBAC_MODEL_CONFIG = rbac_permission_required(
    RBACResourceScope.WORKSPACE, RBACPermission.PLUGIN_PREFERENCES, resource_required=False
)


@console_ns.route("/workspaces/current/model-configs")
class ModelConfigListApi(Resource):
    @console_ns.doc(params=query_params_from_model(ParserListModelConfigs))
    @console_ns.response(200, "Model configs retrieved successfully", console_ns.models[ModelConfigResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def get(self, tenant_id: str):
        """契约 §1：数组直出；model_type 非法 → 400 invalid_model_type。"""
        args = ParserListModelConfigs.model_validate(request.args.to_dict(flat=True))
        model_type = _to_model_type(args.model_type)

        with session_factory.create_session() as session:
            rows = ModelConfigService(session).list_configs(tenant_id, model_type)
            return [
                ModelConfigResponse.model_validate(ModelConfigService.to_dto(row)).model_dump(mode="json")
                for row in rows
            ]

    @console_ns.expect(console_ns.models[ModelConfigCreateRequest.__name__])
    @console_ns.response(201, "Model config created successfully", console_ns.models[ModelConfigResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_user
    @with_current_tenant_id
    def post(self, tenant_id: str, user: Account):
        """契约 §2：201 + DTO；409 name conflict；422 SSRF。"""
        payload = _parse_create(console_ns.payload)

        with _map_service_errors(), session_factory.create_session() as session:
            row = ModelConfigService(session).create(tenant_id, user.id, payload)
            dto = ModelConfigService.to_dto(row)
            session.commit()
        return _response(dto, status=201)


@console_ns.route("/workspaces/current/model-configs/<string:config_id>")
class ModelConfigApi(Resource):
    @console_ns.response(200, "Model config retrieved successfully", console_ns.models[ModelConfigResponse.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def get(self, tenant_id: str, config_id: str):
        """契约 §3：跨租户一律 404 资源隐藏。"""
        with _map_service_errors(), session_factory.create_session() as session:
            row = ModelConfigService(session).get_config(tenant_id, config_id)
            return _response(ModelConfigService.to_dto(row))

    @console_ns.expect(console_ns.models[ModelConfigUpdateRequest.__name__])
    @console_ns.response(200, "Model config updated successfully", console_ns.models[ModelConfigResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_tenant_id
    def put(self, tenant_id: str, config_id: str):
        """契约 §4：secret 字段缺省 = 保留原值；extra_headers 按键合并（空串删除该键）；omit 的 api_base 等不可清空。"""
        payload = _parse_update(console_ns.payload)

        with session_factory.create_session() as session:
            try:
                row = ModelConfigService(session).update(tenant_id, config_id, payload)
            except svc.ModelConfigInUseError as error:
                return _in_use_response(error), 409
            except svc.ModelConfigNotFoundError as error:
                raise ModelConfigNotFound(f"Model config not found: {error}") from error
            except svc.ModelConfigNameConflictError as error:
                raise ModelConfigNameConflict(f"Model config name conflict: {error}") from error
            except svc.ModelEndpointUnsafeError as error:
                raise ModelEndpointUnsafe(str(error)) from error
            dto = ModelConfigService.to_dto(row)
            session.commit()
        return _response(dto)

    @console_ns.response(200, "Model config deleted successfully", console_ns.models[SimpleResultResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_tenant_id
    def delete(self, tenant_id: str, config_id: str):
        """契约 §5：409 时响应附 references 引用清单（前端展示用）。

        引用扫描收口在 service.delete（含兜底），controller 只映射错误，不做双重扫描。
        """
        with session_factory.create_session() as session:
            service = ModelConfigService(session)
            try:
                service.delete(tenant_id, config_id)
            except svc.ModelConfigNotFoundError as error:
                raise ModelConfigNotFound(f"Model config not found: {error}") from error
            except svc.ModelConfigInUseError as error:
                return _in_use_response(error), 409
            session.commit()
        return SimpleResultResponse(result="success").model_dump(mode="json"), 200


@console_ns.route("/workspaces/current/model-configs/<string:config_id>/validate", endpoint="model-config-validate")
class ModelConfigValidateApi(Resource):
    @console_ns.response(200, "Model config validated successfully", console_ns.models[SimpleResultResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_tenant_id
    def post(self, tenant_id: str, config_id: str):
        """契约 §6：用当前存储凭据做最小真实探测。结果不落库。

        400 invalid_model_config / 422 model_endpoint_unsafe / 502 model_provider_unavailable
        （message 透传 InvokeError 摘要）/ 404 model_config_not_found。
        """
        with session_factory.create_session() as session:
            try:
                ModelConfigService(session).probe(tenant_id, config_id)
            except svc.ModelConfigNotFoundError as error:
                raise ModelConfigNotFound(f"Model config not found: {error}") from error
            except ToolSSRFError as error:
                raise ModelEndpointUnsafe(str(error)) from error
            except InvokeBadRequestError as error:
                # 自建端点缺 SSRF 代理等 fail-closed 守卫属端点配置问题（4xx），不是上游失败（502）。
                raise ModelEndpointUnsafe(str(error)) from error
            except InvokeError as error:
                raise ModelProviderUnavailable(str(error)) from error
            except ValueError as error:
                raise InvalidModelConfig(str(error) or "The model config is not valid.") from error
        return SimpleResultResponse(result="success").model_dump(mode="json"), 200


@console_ns.route("/workspaces/current/model-configs/<string:config_id>/enable", endpoint="model-config-enable")
class ModelConfigEnableApi(Resource):
    @console_ns.response(200, "Model config enabled successfully", console_ns.models[SimpleResultResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_tenant_id
    def patch(self, tenant_id: str, config_id: str):
        """契约 §7：启用。"""
        with _map_service_errors(), session_factory.create_session() as session:
            ModelConfigService(session).set_active(tenant_id, config_id, True)
            session.commit()
        return SimpleResultResponse(result="success").model_dump(mode="json"), 200


@console_ns.route("/workspaces/current/model-configs/<string:config_id>/disable", endpoint="model-config-disable")
class ModelConfigDisableApi(Resource):
    @console_ns.response(200, "Model config disabled successfully", console_ns.models[SimpleResultResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_tenant_id
    def patch(self, tenant_id: str, config_id: str):
        """契约 §7：禁用。禁用后 binding resolve 对 Node 侧返回 runtime_model_unavailable（Phase 2）。"""
        with _map_service_errors(), session_factory.create_session() as session:
            ModelConfigService(session).set_active(tenant_id, config_id, False)
            session.commit()
        return SimpleResultResponse(result="success").model_dump(mode="json"), 200


@console_ns.route("/workspaces/current/model-configs/import/aihubmix/preview", endpoint="model-config-import-preview")
class ModelConfigImportAihubmixPreviewApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def get(self, tenant_id: str):
        """契约 §8 预览：翻译旧 aihubmix 插件凭据，不落库、不回传 secret。

        响应 {items: [{source, target, action, existing_id}], skipped: [{source, reason}]}；
        target 只含 has_api_key / extra_header_keys 形态信息。
        """
        with session_factory.create_session() as session:
            return ModelConfigService(session).preview_aihubmix_import(tenant_id)


@console_ns.route("/workspaces/current/model-configs/import/aihubmix", endpoint="model-config-import")
class ModelConfigImportAihubmixApi(Resource):
    @console_ns.expect(console_ns.models[ModelConfigImportConfirmRequest.__name__])
    @console_ns.response(200, "Aihubmix configs imported", console_ns.models[AihubmixImportResultResponse.__name__])
    @setup_required
    @login_required
    @is_admin_or_owner_required
    @_RBAC_MODEL_CONFIG
    @account_initialization_required
    @with_current_user
    @with_current_tenant_id
    def post(self, tenant_id: str, user: Account):
        """契约 §8 确认：幂等按 (tenant, model, litellm_provider, api_base) 去重落库。"""
        try:
            payload = ModelConfigImportConfirmRequest.model_validate(console_ns.payload or {})
        except ValidationError as error:
            raise InvalidModelConfig(str(error)) from error
        if not payload.confirm:
            raise InvalidModelConfig("confirm: true is required to import.")

        with session_factory.create_session() as session:
            result = ModelConfigService(session).confirm_aihubmix_import(tenant_id, user.id)
            session.commit()
        return AihubmixImportResultResponse.model_validate(result).model_dump(mode="json"), 200

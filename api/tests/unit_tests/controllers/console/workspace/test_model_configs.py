"""model_configs console controller 单元测试（agent-model-config Phase 1.4）。

覆盖契约错误矩阵：400 invalid_model_type / invalid_model_config、404 资源隐藏、
409 name_conflict / in_use（附 references）、422 SSRF；以及 DTO 无 secret 泄漏。
装饰器（403/RBAC）属共享 wraps 的既有测试面，此处 unwrap 直测 handler 逻辑。
"""

from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask

from controllers.console.workspace.model_configs import (
    ModelConfigApi,
    ModelConfigDisableApi,
    ModelConfigEnableApi,
    ModelConfigImportAihubmixApi,
    ModelConfigImportAihubmixPreviewApi,
    ModelConfigListApi,
    ModelConfigValidateApi,
)
from core.tools.errors import ToolSSRFError
from graphon.model_runtime.entities.model_entities import ModelType
from graphon.model_runtime.errors.invoke import InvokeAuthorizationError, InvokeBadRequestError
from services.model_config_service import (
    ModelConfigInUseError,
    ModelConfigNameConflictError,
    ModelConfigNotFoundError,
    ModelEndpointUnsafeError,
)

MODULE = "controllers.console.workspace.model_configs"


@pytest.fixture
def service_mock():
    with (
        patch(f"{MODULE}.ModelConfigService") as cls_mock,
        patch(f"{MODULE}.session_factory") as factory_mock,
    ):
        session = MagicMock()
        factory_mock.create_session.return_value.__enter__.return_value = session
        yield cls_mock


def _make_dto(**overrides) -> dict:
    dto = {
        "id": "cfg-1",
        "name": "gpt-4o-prod",
        "model_type": "llm",
        "litellm_provider": "openai",
        "model": "gpt-4o",
        "api_base": None,
        "has_api_key": True,
        "extra_header_keys": ["APP-Code"],
        "default_model_parameters": None,
        "model_info": None,
        "is_active": True,
        "created_at": 1730000000,
        "updated_at": 1730000000,
    }
    dto.update(overrides)
    return dto


class TestListApi:
    def test_get_returns_array_without_secrets(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.get)

        svc = service_mock.return_value
        svc.list_configs.return_value = ["row-a", "row-b"]
        service_mock.to_dto.side_effect = {"row-a": _make_dto(), "row-b": _make_dto(id="cfg-2")}.get

        with app.test_request_context("/", query_string={"model_type": "llm"}):
            result = method(api, "tenant-1")

        assert isinstance(result, list)
        assert len(result) == 2
        body = result[0]
        assert body["has_api_key"] is True
        assert body["extra_header_keys"] == ["APP-Code"]
        assert "api_key" not in body
        assert "encrypted_config" not in body
        assert "sk-" not in str(body)
        kwargs = svc.list_configs.call_args
        assert kwargs[0][0] == "tenant-1" or kwargs.kwargs.get("tenant_id") == "tenant-1"

    def test_get_accepts_underscore_model_type(self, app: Flask, service_mock: MagicMock):
        """契约 §1 wire 形态为下划线六值（前端 tab 键）；后端归一化到 graphon 连字符枚举。"""
        api = ModelConfigListApi()
        method = unwrap(api.get)
        svc = service_mock.return_value
        svc.list_configs.return_value = []

        with app.test_request_context("/", query_string={"model_type": "text_embedding"}):
            result = method(api, "tenant-1")

        assert result == []
        assert svc.list_configs.call_args[0][1] == ModelType.TEXT_EMBEDDING

    def test_get_invalid_model_type_raises_400(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.get)

        with app.test_request_context("/", query_string={"model_type": "nope"}):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1")
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_type"


class TestCreateApi:
    def test_post_created_dto(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)

        svc = service_mock.return_value
        svc.create.return_value = "row-1"
        service_mock.to_dto.return_value = _make_dto()

        payload = {
            "name": "gpt-4o-prod",
            "model_type": "llm",
            "litellm_provider": "openai",
            "model": "gpt-4o",
            "api_key": "sk-secret-1",
            "extra_headers": {"APP-Code": "Dify2025"},
        }
        user = SimpleNamespace(id="acct-1")
        with app.test_request_context("/", json=payload):
            result, status = method(api, "tenant-1", user)

        assert status == 201
        assert result["name"] == "gpt-4o-prod"
        assert "sk-secret-1" not in str(result)
        created_payload = svc.create.call_args[0][2]
        assert created_payload.api_key == "sk-secret-1"
        assert created_payload.extra_headers == {"APP-Code": "Dify2025"}

    def test_post_accepts_underscore_model_type(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)

        svc = service_mock.return_value
        svc.create.return_value = "row-1"
        service_mock.to_dto.return_value = _make_dto(model_type="text_embedding")

        payload = {
            "name": "bge-emb",
            "model_type": "text_embedding",
            "litellm_provider": "openai",
            "model": "bge-m3",
            "api_key": "sk-1",
        }
        with app.test_request_context("/", json=payload):
            result, status = method(api, "tenant-1", SimpleNamespace(id="a"))

        assert status == 201
        assert result["model_type"] == "text_embedding"
        assert svc.create.call_args[0][2].model_type == ModelType.TEXT_EMBEDDING

    def test_post_invalid_model_type_400(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)
        payload = {
            "name": "x",
            "model_type": "nope",
            "litellm_provider": "openai",
            "model": "gpt-4o",
            "api_key": "sk-1",
        }
        with app.test_request_context("/", json=payload):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", SimpleNamespace(id="a"))
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_type"

    def test_post_provider_not_in_whitelist_400(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)
        payload = {
            "name": "x",
            "model_type": "llm",
            "litellm_provider": "evil-provider",
            "model": "gpt-4o",
            "api_key": "sk-1",
        }
        with app.test_request_context("/", json=payload):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", SimpleNamespace(id="a"))
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_config"

    def test_post_name_conflict_409(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)
        service_mock.return_value.create.side_effect = ModelConfigNameConflictError("dup")
        payload = {
            "name": "x",
            "model_type": "llm",
            "litellm_provider": "openai",
            "model": "gpt-4o",
            "api_key": "sk-1",
        }
        with app.test_request_context("/", json=payload):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", SimpleNamespace(id="a"))
        assert excinfo.value.code == 409
        assert excinfo.value.error_code == "model_config_name_conflict"

    def test_post_ssrf_rejected_422(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigListApi()
        method = unwrap(api.post)
        service_mock.return_value.create.side_effect = ModelEndpointUnsafeError("blocked host")
        payload = {
            "name": "x",
            "model_type": "llm",
            "litellm_provider": "openai",
            "model": "gpt-4o",
            "api_base": "http://169.254.169.254/",
            "api_key": "sk-1",
        }
        with app.test_request_context("/", json=payload):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", SimpleNamespace(id="a"))
        assert excinfo.value.code == 422
        assert excinfo.value.error_code == "model_endpoint_unsafe"


class TestDetailApi:
    def test_get_cross_tenant_hidden_404(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.get)
        service_mock.return_value.get_config.side_effect = ModelConfigNotFoundError("cfg-1")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-other", "cfg-1")
        assert excinfo.value.code == 404
        assert excinfo.value.error_code == "model_config_not_found"

    def test_put_update_success(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.put)
        service_mock.return_value.update.return_value = "row-1"
        service_mock.to_dto.return_value = _make_dto(name="renamed")

        with app.test_request_context("/", json={"name": "renamed"}):
            result, status = method(api, "tenant-1", "cfg-1")
        assert status == 200
        assert result["name"] == "renamed"

    def test_put_empty_body_400(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.put)
        with app.test_request_context("/", json={}):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_config"

    def test_put_invalid_api_base_shape_400(self, app: Flask, service_mock: MagicMock):
        """update 与 create 同一 api_base 形态校验：非 http(s) URL → 400 invalid_model_config。"""
        api = ModelConfigApi()
        method = unwrap(api.put)
        with app.test_request_context("/", json={"api_base": "not-a-url"}):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_config"

    def test_put_in_use_identity_change_409(self, app: Flask, service_mock: MagicMock):
        """被引用条目的身份字段改写（name/model/provider/model_type）→ 409 附 references。"""
        api = ModelConfigApi()
        method = unwrap(api.put)
        service_mock.return_value.update.side_effect = ModelConfigInUseError(
            [{"kind": "dataset", "id": "ds-1", "name": "kb"}]
        )

        with app.test_request_context("/", json={"model": "gpt-5"}):
            result, status = method(api, "tenant-1", "cfg-1")
        assert status == 409
        assert result["code"] == "model_config_in_use"
        assert result["references"] == [{"kind": "dataset", "id": "ds-1", "name": "kb"}]

    def test_delete_success(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.delete)
        svc = service_mock.return_value

        with app.test_request_context("/"):
            result, status = method(api, "tenant-1", "cfg-1")
        assert status == 200
        assert result["result"] == "success"
        svc.delete.assert_called_once_with("tenant-1", "cfg-1")

    def test_delete_in_use_409_with_references(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.delete)
        svc = service_mock.return_value
        svc.get_config.return_value = "row-1"
        svc.delete.side_effect = ModelConfigInUseError([{"kind": "dataset", "id": "ds-1", "name": "kb"}])

        with app.test_request_context("/"):
            result, status = method(api, "tenant-1", "cfg-1")
        assert status == 409
        assert result["code"] == "model_config_in_use"
        assert result["references"] == [{"kind": "dataset", "id": "ds-1", "name": "kb"}]
        svc.find_references.assert_not_called()  # 引用扫描收口在 service.delete，不做双重扫描

    def test_delete_cross_tenant_hidden_404(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigApi()
        method = unwrap(api.delete)
        service_mock.return_value.delete.side_effect = ModelConfigNotFoundError("cfg-1")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-other", "cfg-1")
        assert excinfo.value.code == 404
        assert excinfo.value.error_code == "model_config_not_found"


class TestEnableDisableApi:
    def test_enable_sets_active_true(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigEnableApi()
        method = unwrap(api.patch)
        svc = service_mock.return_value
        svc.set_active.return_value = "row-1"

        with app.test_request_context("/"):
            result, status = method(api, "tenant-1", "cfg-1")
        assert status == 200
        assert result["result"] == "success"
        svc.set_active.assert_called_once_with("tenant-1", "cfg-1", True)

    def test_disable_missing_404(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigDisableApi()
        method = unwrap(api.patch)
        service_mock.return_value.set_active.side_effect = ModelConfigNotFoundError("cfg-1")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 404
        assert excinfo.value.error_code == "model_config_not_found"


class TestValidateApi:
    """契约 §6：探测端点错误矩阵（200/400/422/502/404）。"""

    def _method(self, app: Flask):
        api = ModelConfigValidateApi()
        return api, unwrap(api.post)

    def test_validate_success_returns_200(self, app: Flask, service_mock: MagicMock):
        api, method = self._method(app)
        svc = service_mock.return_value

        with app.test_request_context("/"):
            result, status = method(api, "tenant-1", "cfg-1")

        assert status == 200
        assert result["result"] == "success"
        svc.probe.assert_called_once_with("tenant-1", "cfg-1")

    def test_validate_missing_raises_404(self, app: Flask, service_mock: MagicMock):
        api, method = self._method(app)
        service_mock.return_value.probe.side_effect = ModelConfigNotFoundError("cfg-x")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-x")
        assert excinfo.value.code == 404
        assert excinfo.value.error_code == "model_config_not_found"

    def test_validate_unprobable_type_raises_400(self, app: Flask, service_mock: MagicMock):
        api, method = self._method(app)
        service_mock.return_value.probe.side_effect = ValueError("model type tts does not support endpoint probing")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 400
        assert excinfo.value.error_code == "invalid_model_config"

    def test_validate_ssrf_rejected_raises_422(self, app: Flask, service_mock: MagicMock):
        api, method = self._method(app)
        service_mock.return_value.probe.side_effect = ToolSSRFError("Outbound URL contains a non-public IP address")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 422
        assert excinfo.value.error_code == "model_endpoint_unsafe"

    def test_validate_proxy_missing_maps_to_422(self, app: Flask, service_mock: MagicMock):
        """自建端点缺 SSRF 代理（fail-closed 守卫）是端点配置问题 → 422，不是上游 502。"""
        api = ModelConfigValidateApi()
        method = unwrap(api.post)
        service_mock.return_value.probe.side_effect = InvokeBadRequestError(
            description="custom model endpoint requires the Dify SSRF proxy"
        )

        with app.test_request_context("/", method="POST"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 422
        assert excinfo.value.error_code == "model_endpoint_unsafe"

    def test_validate_upstream_failure_raises_502(self, app: Flask, service_mock: MagicMock):
        api, method = self._method(app)
        service_mock.return_value.probe.side_effect = InvokeAuthorizationError("Incorrect API key provided")

        with app.test_request_context("/"):
            with pytest.raises(Exception) as excinfo:
                method(api, "tenant-1", "cfg-1")
        assert excinfo.value.code == 502
        assert excinfo.value.error_code == "model_provider_unavailable"
        assert "Incorrect API key provided" in excinfo.value.description


class TestImportAihubmixPreviewApi:
    """契约 §8 预览端点。"""

    def test_get_passthrough_service_result(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigImportAihubmixPreviewApi()
        method = unwrap(api.get)
        service_mock.return_value.preview_aihubmix_import.return_value = {
            "items": [{"source": {"credential_id": "c1"}, "target": {"name": "aihubmix-glm"}}],
            "skipped": [],
        }

        with app.test_request_context("/"):
            result = method(api, "tenant-1")

        assert result["items"][0]["target"]["name"] == "aihubmix-glm"
        service_mock.return_value.preview_aihubmix_import.assert_called_once_with("tenant-1")


class TestImportAihubmixApi:
    """契约 §8 确认端点。"""

    def test_post_without_confirm_raises_400(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigImportAihubmixApi()
        method = unwrap(api.post)

        for payload in ({}, {"confirm": False}):
            with app.test_request_context("/", json=payload):
                with pytest.raises(Exception) as excinfo:
                    method(api, "tenant-1", SimpleNamespace(id="acct-1"))
            assert excinfo.value.code == 400
            assert excinfo.value.error_code == "invalid_model_config"
        service_mock.return_value.confirm_aihubmix_import.assert_not_called()

    def test_post_confirm_returns_counts_and_dtos(self, app: Flask, service_mock: MagicMock):
        api = ModelConfigImportAihubmixApi()
        method = unwrap(api.post)
        service_mock.return_value.confirm_aihubmix_import.return_value = {
            "imported": 1,
            "reused": 2,
            "items": [_make_dto(name="aihubmix-glm-4.6")],
        }

        with app.test_request_context("/", json={"confirm": True}):
            result, status = method(api, "tenant-1", SimpleNamespace(id="acct-1"))

        assert status == 200
        assert result["imported"] == 1
        assert result["reused"] == 2
        assert result["items"][0]["name"] == "aihubmix-glm-4.6"
        service_mock.return_value.confirm_aihubmix_import.assert_called_once_with("tenant-1", "acct-1")

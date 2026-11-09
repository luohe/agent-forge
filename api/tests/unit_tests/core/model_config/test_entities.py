import pytest
from pydantic import ValidationError

from core.model_config.entities import (
    SUPPORTED_LITELLM_PROVIDERS,
    ModelConfigCreatePayload,
    ModelConfigUpdatePayload,
    validate_litellm_provider,
)
from graphon.model_runtime.entities.model_entities import ModelType


class TestValidateLitellmProvider:
    def test_whitelist_accepts_common_providers(self):
        for provider in ("openai", "anthropic", "gemini", "deepseek"):
            validate_litellm_provider(provider)

    def test_rejects_unknown_provider(self):
        with pytest.raises(ValueError, match="litellm_provider"):
            validate_litellm_provider("not-a-provider")

    def test_plugin_style_id_is_rejected(self):
        with pytest.raises(ValueError, match="litellm_provider"):
            validate_litellm_provider("langgenius/aihubmix/aihubmix")

    def test_whitelist_is_frozen(self):
        assert all(isinstance(p, str) for p in SUPPORTED_LITELLM_PROVIDERS)
        assert all(p for p in SUPPORTED_LITELLM_PROVIDERS)
        assert "openai" in SUPPORTED_LITELLM_PROVIDERS
        assert "anthropic" in SUPPORTED_LITELLM_PROVIDERS


class TestCreatePayload:
    def _base(self, **overrides):
        payload = {
            "name": "gpt-4o-prod",
            "model_type": ModelType.LLM.value,
            "litellm_provider": "openai",
            "model": "gpt-4o",
            "api_key": "sk-secret",
        }
        payload.update(overrides)
        return payload

    def test_valid_minimal(self):
        p = ModelConfigCreatePayload(**self._base())
        assert p.name == "gpt-4o-prod"
        assert p.api_base is None
        assert p.extra_headers == {}

    def test_name_is_stripped(self):
        p = ModelConfigCreatePayload(**self._base(name="  gpt-4o  "))
        assert p.name == "gpt-4o"

    def test_blank_name_rejected(self):
        with pytest.raises(ValidationError):
            ModelConfigCreatePayload(**self._base(name="   "))

    def test_unknown_provider_rejected(self):
        with pytest.raises(ValidationError):
            ModelConfigCreatePayload(**self._base(litellm_provider="acme/whatever"))

    def test_model_type_must_be_one_of_six(self):
        with pytest.raises(ValidationError):
            ModelConfigCreatePayload(**self._base(model_type="completions"))

    @pytest.mark.parametrize("model_type", [t.value for t in ModelType])
    def test_all_six_model_types_accepted(self, model_type):
        p = ModelConfigCreatePayload(**self._base(model_type=model_type))
        assert p.model_type.value == model_type

    def test_api_base_validated_as_http_url(self):
        with pytest.raises(ValidationError):
            ModelConfigCreatePayload(**self._base(api_base="not-a-url"))
        p = ModelConfigCreatePayload(**self._base(api_base="https://gw.example.com/v1"))
        assert p.api_base == "https://gw.example.com/v1"

    def test_extra_headers_keys_must_be_nonempty(self):
        with pytest.raises(ValidationError):
            ModelConfigCreatePayload(**self._base(extra_headers={"": "v"}))


class TestUpdatePayload:
    def test_secret_omitted_means_keep(self):
        p = ModelConfigUpdatePayload(name="new-name")
        assert p.api_key is None
        assert p.extra_headers is None

    def test_partial_fields(self):
        p = ModelConfigUpdatePayload(name="n2", is_active=False)
        assert p.model_type is None
        assert p.litellm_provider is None
        assert p.is_active is False

    def test_empty_update_rejected(self):
        with pytest.raises(ValidationError):
            ModelConfigUpdatePayload()

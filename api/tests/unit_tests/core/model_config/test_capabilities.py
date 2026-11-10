from unittest.mock import patch

from core.model_config import capabilities
from graphon.model_runtime.entities.model_entities import ModelFeature, ModelPropertyKey, ModelType


def _litellm_info(**overrides):
    base = {
        "max_input_tokens": 128000,
        "max_output_tokens": 8192,
        "supports_vision": True,
        "supports_function_calling": True,
        "supports_response_schema": True,
    }
    base.update(overrides)
    return base


class TestEffectiveModelSchema:
    def test_litellm_builtin_supplies_capabilities_when_no_override(self):
        with patch.object(capabilities.litellm, "get_model_info", return_value=_litellm_info()):
            entity = capabilities.effective_model_schema(
                model="gpt-4o", litellm_provider="openai", model_type=ModelType.LLM, override=None
            )
        assert ModelFeature.VISION in entity.features
        assert ModelFeature.TOOL_CALL in entity.features
        assert ModelFeature.STRUCTURED_OUTPUT in entity.features
        assert entity.model_properties[ModelPropertyKey.CONTEXT_SIZE] == 128000
        max_tokens_rule = next(r for r in entity.parameter_rules if r.name == "max_tokens")
        assert max_tokens_rule.max == 8192

    def test_unknown_model_falls_back_to_conservative_defaults(self):
        with patch.object(capabilities.litellm, "get_model_info", side_effect=Exception("unknown")):
            entity = capabilities.effective_model_schema(
                model="my-private-model", litellm_provider="openai", model_type=ModelType.LLM, override=None
            )
        assert entity.features in (None, [])
        assert entity.model_properties[ModelPropertyKey.CONTEXT_SIZE] > 0
        assert entity.model_type == ModelType.LLM

    def test_override_wins_over_litellm_builtin(self):
        with patch.object(capabilities.litellm, "get_model_info", return_value=_litellm_info()):
            entity = capabilities.effective_model_schema(
                model="gpt-4o",
                litellm_provider="openai",
                model_type=ModelType.LLM,
                override={"supports_vision": False, "max_input_tokens": 32000, "max_output_tokens": 4096},
            )
        assert ModelFeature.VISION not in (entity.features or [])
        assert entity.model_properties[ModelPropertyKey.CONTEXT_SIZE] == 32000
        max_tokens_rule = next(r for r in entity.parameter_rules if r.name == "max_tokens")
        assert max_tokens_rule.max == 4096

    def test_embedding_model_uses_max_chunks_property(self):
        with patch.object(capabilities.litellm, "get_model_info", return_value={"max_input_tokens": 8192}):
            entity = capabilities.effective_model_schema(
                model="bge-m3",
                litellm_provider="openai",
                model_type=ModelType.TEXT_EMBEDDING,
                override={"max_chunks": 512},
            )
        assert entity.model_type == ModelType.TEXT_EMBEDDING
        assert entity.model_properties[ModelPropertyKey.MAX_CHUNKS] == 512

    def test_mode_property_matches_model_type(self):
        with patch.object(capabilities.litellm, "get_model_info", return_value={}):
            entity = capabilities.effective_model_schema(
                model="x", litellm_provider="openai", model_type=ModelType.RERANK, override=None
            )
        assert entity.model_properties[ModelPropertyKey.MODE] == ModelType.RERANK.value

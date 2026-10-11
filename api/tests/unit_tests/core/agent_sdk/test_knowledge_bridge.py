"""Unit tests for knowledge_bridge — lossless mapping of ``knowledge.sets`` into
runtime knowledge config, plus the tool/eager split the Runner consumes.

Both :func:`build_knowledge_layer_config` and :func:`split_knowledge_runtime` are
pure (no DB, no SDK, no Docker), so they are asserted in isolation.
"""

from __future__ import annotations

from core.agent_sdk.adapters.knowledge_bridge import (
    KNOWLEDGE_BASE_TOOL_NAME,
    build_knowledge_layer_config,
    split_knowledge_runtime,
)
from models.agent_config_entities import (
    AgentKnowledgeMetadataCondition,
    AgentKnowledgeMetadataConditions,
    AgentKnowledgeMetadataFilteringConfig,
    AgentKnowledgeQueryConfig,
    AgentKnowledgeRerankingModelConfig,
    AgentKnowledgeRetrievalConfig,
    AgentKnowledgeSetConfig,
    AgentKnowledgeWeightedScoreConfig,
    AgentSoulConfig,
    AgentSoulKnowledgeConfig,
)


def _soul(*sets: AgentKnowledgeSetConfig) -> AgentSoulConfig:
    return AgentSoulConfig(knowledge=AgentSoulKnowledgeConfig(sets=list(sets)))


def _set(
    *,
    id: str,
    name: str,
    datasets: list[str],
    mode: str = "generated_query",
    value: str | None = None,
    retrieval: AgentKnowledgeRetrievalConfig | None = None,
    metadata_filtering: AgentKnowledgeMetadataFilteringConfig | None = None,
) -> AgentKnowledgeSetConfig:
    return AgentKnowledgeSetConfig(
        id=id,
        name=name,
        datasets=[{"id": d} for d in datasets],
        query=AgentKnowledgeQueryConfig(mode=mode, value=value),
        retrieval=retrieval or AgentKnowledgeRetrievalConfig(mode="multiple", top_k=5),
        metadata_filtering=metadata_filtering or AgentKnowledgeMetadataFilteringConfig(mode="disabled"),
    )


# --- build_knowledge_layer_config ---------------------------------------------


def test_empty_sets_returns_none() -> None:
    assert build_knowledge_layer_config(_soul()) is None


def test_maps_multiple_sets_losslessly() -> None:
    layer = build_knowledge_layer_config(
        _soul(
            _set(id="s1", name="产品手册", datasets=["d1", "d2"], mode="generated_query"),
            _set(id="s2", name="客服话术", datasets=["d3"], mode="user_query", value="退货政策"),
        )
    )
    assert layer is not None
    assert [s.id for s in layer.sets] == ["s1", "s2"]
    assert [s.dataset_ids for s in layer.sets] == [["d1", "d2"], ["d3"]]
    assert layer.sets[0].query.mode == "generated_query"
    assert layer.sets[1].query.mode == "user_query"
    assert layer.sets[1].query.value == "退货政策"


def test_maps_retrieval_full_controls() -> None:
    retrieval = AgentKnowledgeRetrievalConfig(
        mode="multiple",
        top_k=7,
        score_threshold=0.4,
        reranking_mode="reranking_model",
        reranking_enable=True,
        reranking_model=AgentKnowledgeRerankingModelConfig(provider="p", model="m"),
    )
    layer = build_knowledge_layer_config(_soul(_set(id="s1", name="n", datasets=["d1"], retrieval=retrieval)))
    assert layer is not None
    mapped = layer.sets[0].retrieval
    assert mapped.top_k == 7
    assert mapped.score_threshold == 0.4
    assert mapped.reranking_model.provider == "p"
    assert mapped.reranking_model.model == "m"


def test_score_threshold_none_becomes_zero() -> None:
    retrieval = AgentKnowledgeRetrievalConfig(mode="multiple", top_k=5, score_threshold=None)
    layer = build_knowledge_layer_config(_soul(_set(id="s1", name="n", datasets=["d1"], retrieval=retrieval)))
    assert layer is not None
    assert layer.sets[0].retrieval.score_threshold == 0.0


def test_weights_drop_weight_type_and_keep_nested_settings() -> None:
    weights = AgentKnowledgeWeightedScoreConfig(
        weight_type="semantic",
        vector_setting={"embedding_provider_name": "p", "embedding_model_name": "m"},
        keyword_setting={"keyword_weight": 0.5},
    )
    retrieval = AgentKnowledgeRetrievalConfig(mode="multiple", top_k=5, weights=weights)
    layer = build_knowledge_layer_config(_soul(_set(id="s1", name="n", datasets=["d1"], retrieval=retrieval)))
    assert layer is not None
    assert layer.sets[0].retrieval.weights == {
        "vector_setting": {"embedding_provider_name": "p", "embedding_model_name": "m"},
        "keyword_setting": {"keyword_weight": 0.5},
    }


def test_metadata_filtering_manual_conditions() -> None:
    filtering = AgentKnowledgeMetadataFilteringConfig(
        mode="manual",
        conditions=AgentKnowledgeMetadataConditions(
            logical_operator="and",
            conditions=[AgentKnowledgeMetadataCondition(name="品类", comparison_operator="is", value="手机")],
        ),
    )
    layer = build_knowledge_layer_config(
        _soul(_set(id="s1", name="n", datasets=["d1"], metadata_filtering=filtering))
    )
    assert layer is not None
    mapped = layer.sets[0].metadata_filtering
    assert mapped.mode == "manual"
    assert mapped.conditions.logical_operator == "and"
    assert mapped.conditions.conditions[0].name == "品类"
    assert mapped.conditions.conditions[0].value == "手机"


# --- split_knowledge_runtime ---------------------------------------------------


def test_split_empty_layer() -> None:
    assert split_knowledge_runtime(None) == ([], [])


def test_split_generated_sets_to_single_tool_and_user_sets_to_eager() -> None:
    layer = build_knowledge_layer_config(
        _soul(
            _set(id="s1", name="产品手册", datasets=["d1"], mode="generated_query"),
            _set(id="s2", name="客服话术", datasets=["d2"], mode="user_query", value="退货政策"),
        )
    )
    tools, eager = split_knowledge_runtime(layer)
    assert len(tools) == 1
    assert tools[0]["name"] == KNOWLEDGE_BASE_TOOL_NAME
    assert tools[0]["json_schema"]["properties"]["set_name"]["enum"] == ["产品手册"]
    # The descriptor carries serialized set configs for the Node to resolve at call time.
    assert [s["id"] for s in tools[0]["sets"]] == ["s1"]

    assert len(eager) == 1
    assert eager[0]["id"] == "s2"
    assert eager[0]["query"]["value"] == "退货政策"
    assert eager[0]["datasets"] == [{"id": "d2", "name": None, "description": None}]


def test_no_generated_sets_yields_no_tool() -> None:
    layer = build_knowledge_layer_config(
        _soul(_set(id="s1", name="n", datasets=["d1"], mode="user_query", value="v"))
    )
    tools, eager = split_knowledge_runtime(layer)
    assert tools == []
    assert len(eager) == 1


def test_no_user_query_sets_yields_no_eager() -> None:
    layer = build_knowledge_layer_config(
        _soul(_set(id="s1", name="n", datasets=["d1"], mode="generated_query"))
    )
    tools, eager = split_knowledge_runtime(layer)
    assert len(tools) == 1
    assert eager == []
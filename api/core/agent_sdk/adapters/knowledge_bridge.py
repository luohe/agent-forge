"""knowledge_bridge — map an Agent's ``knowledge.sets`` into runtime knowledge config.

This is the bridge's data layer for the Agent v2 knowledge-retrieval feature. It
turns the persisted ``AgentSoulConfig.knowledge`` selection into two runtime
artifacts, both pure and transport-safe (no ``claude_agent_sdk`` import, no DB, no
SDK objects; it runs in the provisioning process where the snapshot lives):

1. :func:`build_knowledge_layer_config` — the lossless mapping of every configured
   knowledge set into a :class:`DifyKnowledgeBaseLayerConfig` (the shape the runtime
   consumes, mirroring dify-main's ``build_knowledge_layer_config``).
2. :func:`split_knowledge_runtime` — partition that config into the two runtime
   payloads the Runner actually needs:

   - a ``knowledge_tools`` descriptor carrying the unified ``knowledge_base_search``
     tool (generated-query sets; one stable tool whose schema enumerates set names);
   - an ``eager_knowledge_queries`` list (user-query sets) the Runner injects as an
     eager user prompt on session entry.

The model-visible tool identity stays fixed at ``knowledge_base_search``; set names
are the only model-visible selection labels. Dataset ids, retrieval controls,
metadata filtering, and caller identity remain config/runtime concerns outside the
tool schema (mirroring dify-main's knowledge layer).
"""

from __future__ import annotations

from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from models.agent_config_entities import (
    AgentKnowledgeMetadataFilteringConfig,
    AgentKnowledgeModelConfig,
    AgentKnowledgeRetrievalConfig,
    AgentKnowledgeSetConfig,
    AgentSoulConfig,
)


class DifyKnowledgeModelConfig(BaseModel):
    """Static model configuration forwarded to the inner retrieval API."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    provider: str
    name: str
    mode: str
    completion_params: dict[str, Any] = Field(default_factory=dict)


class DifyKnowledgeRerankingModelConfig(BaseModel):
    """Reranking model settings for multiple-mode retrieval."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    provider: str
    model: str


class DifyKnowledgeDatasetConfig(BaseModel):
    """One dataset selected by a knowledge set (only ``id`` drives retrieval)."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    id: str
    name: str | None = None
    description: str | None = None


class DifyKnowledgeQueryConfig(BaseModel):
    """Query policy for one knowledge set."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    mode: Literal["user_query", "generated_query"]
    value: str | None = None


class DifyKnowledgeRetrievalConfig(BaseModel):
    """Static retrieval controls mirrored into the inner API request."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    mode: Literal["multiple", "single"]
    top_k: int | None = Field(default=None, ge=1)
    score_threshold: float = 0.0
    reranking_mode: str = "reranking_model"
    reranking_enable: bool = True
    reranking_model: DifyKnowledgeRerankingModelConfig | None = None
    weights: dict[str, Any] | None = None
    model: DifyKnowledgeModelConfig | None = None


class DifyKnowledgeMetadataCondition(BaseModel):
    """One manual metadata filter clause."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    name: str
    comparison_operator: str
    value: str | list[str] | int | float | None = None


class DifyKnowledgeMetadataConditions(BaseModel):
    """Boolean composition for manual metadata filtering."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    logical_operator: Literal["and", "or"] = "and"
    conditions: list[DifyKnowledgeMetadataCondition]


class DifyKnowledgeMetadataFilteringConfig(BaseModel):
    """Static metadata filtering controls for the inner API request."""

    model_config: ConfigDict = ConfigDict(extra="forbid", populate_by_name=True)

    mode: Literal["disabled", "automatic", "manual"] = "disabled"
    metadata_model_config: DifyKnowledgeModelConfig | None = Field(default=None, alias="model_config")
    conditions: DifyKnowledgeMetadataConditions | None = None


class DifyKnowledgeSetConfig(BaseModel):
    """One independently searchable or eagerly-preloaded knowledge set."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    id: str
    name: str
    description: str | None = None
    datasets: list[DifyKnowledgeDatasetConfig]
    query: DifyKnowledgeQueryConfig
    retrieval: DifyKnowledgeRetrievalConfig
    metadata_filtering: DifyKnowledgeMetadataFilteringConfig = Field(
        default_factory=DifyKnowledgeMetadataFilteringConfig
    )

    @property
    def dataset_ids(self) -> list[str]:
        """Return the selected dataset ids for the inner retrieval request."""
        return [dataset.id for dataset in self.datasets]


class DifyKnowledgeBaseLayerConfig(BaseModel):
    """Public config for one knowledge-base layer."""

    model_config: ConfigDict = ConfigDict(extra="forbid")

    sets: list[DifyKnowledgeSetConfig]
    max_result_content_chars: int = Field(default=2000, ge=1)
    max_observation_chars: int = Field(default=12000, ge=1)


# Fixed model-visible tool identity (mirroring dify-main's knowledge layer).
KNOWLEDGE_BASE_TOOL_NAME = "knowledge_base_search"
KNOWLEDGE_BASE_TOOL_DESCRIPTION = (
    "Search a configured knowledge set. Pick one configured set_name and provide a focused search query."
)


def build_knowledge_layer_config(agent_soul: AgentSoulConfig) -> DifyKnowledgeBaseLayerConfig | None:
    """Map Agent Soul knowledge sets into one knowledge-base layer config (lossless).

    Runtime mapping is intentionally lossless: every configured set is forwarded with
    its query policy, dataset refs, retrieval controls, and metadata-filtering
    controls. An empty ``knowledge.sets`` returns ``None`` so callers express "no
    knowledge layer" uniformly.
    """
    sets = agent_soul.knowledge.sets
    if not sets:
        return None
    return DifyKnowledgeBaseLayerConfig(
        sets=[_map_set(knowledge_set) for knowledge_set in sets],
    )


def _map_set(knowledge_set: AgentKnowledgeSetConfig) -> DifyKnowledgeSetConfig:
    return DifyKnowledgeSetConfig(
        id=knowledge_set.id,
        name=knowledge_set.name,
        description=knowledge_set.description,
        datasets=[_map_dataset(dataset) for dataset in knowledge_set.datasets],
        query=DifyKnowledgeQueryConfig(
            mode=cast(Literal["user_query", "generated_query"], knowledge_set.query.mode.value),
            value=knowledge_set.query.value,
        ),
        retrieval=_map_retrieval(knowledge_set.retrieval),
        metadata_filtering=_map_metadata_filtering(knowledge_set.metadata_filtering),
    )


def _map_dataset(dataset: object) -> DifyKnowledgeDatasetConfig:
    dataset_id = str(getattr(dataset, "id", None) or "")
    return DifyKnowledgeDatasetConfig(
        id=dataset_id,
        name=cast(Any, getattr(dataset, "name", None)),
        description=cast(Any, getattr(dataset, "description", None)),
    )


def _map_retrieval(retrieval: AgentKnowledgeRetrievalConfig) -> DifyKnowledgeRetrievalConfig:
    weights = None
    if retrieval.weights is not None:
        # The runtime payload only consumes the nested vector/keyword settings;
        # ``weight_type`` is an API-side authoring detail and must not leak inward.
        weights = (
            {
                key: value
                for key, value in {
                    "vector_setting": retrieval.weights.vector_setting,
                    "keyword_setting": retrieval.weights.keyword_setting,
                }.items()
                if value is not None
            }
            or None
        )
    return DifyKnowledgeRetrievalConfig(
        mode=retrieval.mode,
        top_k=retrieval.top_k,
        score_threshold=retrieval.score_threshold or 0.0,
        reranking_mode=retrieval.reranking_mode,
        reranking_enable=retrieval.reranking_enable,
        reranking_model=(
            DifyKnowledgeRerankingModelConfig(
                provider=retrieval.reranking_model.provider,
                model=retrieval.reranking_model.model,
            )
            if retrieval.reranking_model is not None
            else None
        ),
        weights=weights,
        model=_map_model(retrieval.model),
    )


def _map_metadata_filtering(
    metadata_filtering: AgentKnowledgeMetadataFilteringConfig,
) -> DifyKnowledgeMetadataFilteringConfig:
    return DifyKnowledgeMetadataFilteringConfig(
        mode=metadata_filtering.mode,
        metadata_model_config=_map_model(metadata_filtering.metadata_model_config),
        conditions=(
            DifyKnowledgeMetadataConditions(
                logical_operator=metadata_filtering.conditions.logical_operator,
                conditions=[
                    DifyKnowledgeMetadataCondition(
                        name=condition.name,
                        comparison_operator=condition.comparison_operator,
                        value=condition.value,
                    )
                    for condition in metadata_filtering.conditions.conditions
                ],
            )
            if metadata_filtering.conditions is not None
            else None
        ),
    )


def _map_model(model: AgentKnowledgeModelConfig | None) -> DifyKnowledgeModelConfig | None:
    if model is None:
        return None
    return DifyKnowledgeModelConfig(
        provider=model.provider,
        name=model.name,
        mode=model.mode,
        completion_params=model.completion_params,
    )


def split_knowledge_runtime(
    layer_config: DifyKnowledgeBaseLayerConfig | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Partition a knowledge layer config into ``(knowledge_tools, eager_knowledge_queries)``.

    ``knowledge_tools`` is either empty (no generated-query sets) or one descriptor
    for the unified ``knowledge_base_search`` tool whose schema enumerates the
    generated-query set names. ``eager_knowledge_queries`` holds the serialized
    user-query sets the Runner injects as an eager prompt on session entry.
    """
    if layer_config is None:
        return [], []

    generated_sets = [s for s in layer_config.sets if s.query.mode == "generated_query"]
    user_query_sets = [s for s in layer_config.sets if s.query.mode == "user_query"]

    knowledge_tools: list[dict[str, Any]] = []
    if generated_sets:
        knowledge_tools.append(_build_search_tool_descriptor(generated_sets))

    eager_knowledge_queries: list[dict[str, Any]] = []
    for knowledge_set in user_query_sets:
        eager_knowledge_queries.append(knowledge_set.model_dump(mode="json"))

    return knowledge_tools, eager_knowledge_queries


def _build_search_tool_descriptor(generated_sets: list[DifyKnowledgeSetConfig]) -> dict[str, Any]:
    """Build the ``knowledge_base_search`` tool descriptor for generated-query sets.

    The descriptor carries the tool's name/description/schema plus the full serialized
    set configs so the Node can resolve dataset ids / retrieval controls / metadata
    filtering at execution time from the forwarded ``set_name`` (the container never
    holds the tenant-scoped dataset identity — the Node re-derives tenant from app_id
    and re-validates dataset ownership in the service layer).
    """
    return {
        "name": KNOWLEDGE_BASE_TOOL_NAME,
        "description": _tool_description(generated_sets),
        "json_schema": _tool_schema(generated_sets),
        "sets": [knowledge_set.model_dump(mode="json") for knowledge_set in generated_sets],
    }


def _tool_schema(generated_sets: list[DifyKnowledgeSetConfig]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "set_name": {
                "type": "string",
                "enum": [knowledge_set.name for knowledge_set in generated_sets],
                "description": "Knowledge set to search.",
            },
            "query": {"type": "string", "description": "Search query for the selected knowledge set."},
        },
        "required": ["set_name", "query"],
        "additionalProperties": False,
    }


def _tool_description(generated_sets: list[DifyKnowledgeSetConfig]) -> str:
    set_descriptions = []
    for knowledge_set in generated_sets:
        if knowledge_set.description:
            set_descriptions.append(f"{knowledge_set.name}: {knowledge_set.description}")
        else:
            set_descriptions.append(knowledge_set.name)
    return f"{KNOWLEDGE_BASE_TOOL_DESCRIPTION} Configured sets: {', '.join(set_descriptions)}."


__all__ = [
    "DifyKnowledgeBaseLayerConfig",
    "DifyKnowledgeSetConfig",
    "KNOWLEDGE_BASE_TOOL_NAME",
    "build_knowledge_layer_config",
    "split_knowledge_runtime",
]
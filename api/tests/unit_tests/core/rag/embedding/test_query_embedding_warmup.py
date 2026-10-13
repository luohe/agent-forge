"""Configured user-query prompts are embedded once per dataset model."""

from core.rag.embedding.query_embedding_warmup import user_query_warmup_jobs
from models.agent_config_entities import (
    AgentKnowledgeDatasetConfig,
    AgentKnowledgeQueryConfig,
    AgentKnowledgeRetrievalConfig,
    AgentKnowledgeSetConfig,
    AgentSoulConfig,
    AgentSoulKnowledgeConfig,
)


def _set(set_id: str, mode: str, value: str | None, dataset_id: str) -> AgentKnowledgeSetConfig:
    return AgentKnowledgeSetConfig(
        id=set_id,
        name=set_id,
        datasets=[AgentKnowledgeDatasetConfig(id=dataset_id, name="docs")],
        query=AgentKnowledgeQueryConfig(mode=mode, value=value),
        retrieval=AgentKnowledgeRetrievalConfig(mode="multiple", top_k=3, reranking_enable=False),
    )


def test_user_query_jobs_follow_each_dataset_model() -> None:
    config = AgentSoulConfig(
        knowledge=AgentSoulKnowledgeConfig(
            sets=[
                _set("set-1", "user_query", "将计费系统的设计内容总结出来", "dataset-1"),
                AgentKnowledgeSetConfig(
                    id="set-2",
                    name="shared",
                    datasets=[
                        AgentKnowledgeDatasetConfig(id="dataset-1"),
                        AgentKnowledgeDatasetConfig(id="dataset-2"),
                    ],
                    query=AgentKnowledgeQueryConfig(mode="user_query", value="退货政策"),
                    retrieval=AgentKnowledgeRetrievalConfig(mode="multiple", top_k=3, reranking_enable=False),
                ),
                _set("set-3", "generated_query", None, "dataset-1"),
                _set("set-4", "user_query", "  ", "dataset-3"),
            ]
        )
    )
    models = {
        "dataset-1": ("openai", "text-embedding-3"),
        "dataset-2": ("openai", "text-embedding-3"),
        "dataset-3": ("openai", "text-embedding-3"),
    }

    assert user_query_warmup_jobs(config, models) == [
        ("openai", "text-embedding-3", "将计费系统的设计内容总结出来"),
        ("openai", "text-embedding-3", "退货政策"),
    ]

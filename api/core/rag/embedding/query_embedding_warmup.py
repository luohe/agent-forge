"""Keep configured ``user_query`` embeddings in Redis across sessions.

The prompt is fixed in the agent config, and the same model returns the same
vector. Session open only needs the vector-store lookup. This module computes
that vector once per snapshot and leaves it without the 600-second sliding TTL
used for ad-hoc queries.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.db.session_factory import session_factory
from core.model_manager import ModelManager
from core.rag.embedding.cached_embedding import CacheEmbedding
from graphon.model_runtime.entities.model_entities import ModelType
from models import App
from models.agent import AgentConfigSnapshot
from models.agent_config_entities import AgentKnowledgeQueryMode, AgentSoulConfig
from models.dataset import Dataset

logger = logging.getLogger(__name__)

# (app_id, snapshot_id) already written into Redis by this process.
_WARMED: set[tuple[str, str]] = set()


def user_query_warmup_jobs(
    config: AgentSoulConfig,
    dataset_models: dict[str, tuple[str, str]],
) -> list[tuple[str, str, str]]:
    """Return ``(provider, model, query)`` jobs for fixed prompts.

    One job per dataset embedding model. Two datasets that share a model produce
    one job. Generated queries and blank prompts are omitted.
    """
    jobs: set[tuple[str, str, str]] = set()
    for knowledge_set in config.knowledge.sets:
        if knowledge_set.query.mode != AgentKnowledgeQueryMode.USER_QUERY:
            continue
        text = (knowledge_set.query.value or "").strip()
        if not text:
            continue
        for dataset in knowledge_set.datasets:
            dataset_id = (dataset.id or "").strip()
            model = dataset_models.get(dataset_id)
            if model is None:
                continue
            provider, model_name = model
            if provider and model_name:
                jobs.add((provider, model_name, text))
    return sorted(jobs)


def warm_app_user_query_embeddings(app_id: str) -> None:
    """Remember this app's configured query embeddings. Failures stay local."""
    try:
        _warm_app_user_query_embeddings(app_id)
    except Exception:
        logger.warning("user query embedding warmup failed for app %s", app_id, exc_info=True)


def _warm_app_user_query_embeddings(app_id: str) -> None:
    loaded = _load_warmup(app_id)
    if loaded is None:
        return
    snapshot_id, tenant_id, jobs = loaded
    token = (app_id, snapshot_id)
    if token in _WARMED or not jobs:
        _WARMED.add(token)
        return
    if _remember(tenant_id, jobs):
        _WARMED.add(token)


def _load_warmup(app_id: str) -> tuple[str, str, list[tuple[str, str, str]]] | None:
    with session_factory.create_session() as session:
        app = session.scalar(select(App).where(App.id == app_id))
        if app is None:
            return None
        agent = app.agent_app_binding_with_session(session=session)
        if agent is None or not agent.active_config_snapshot_id:
            return None
        snapshot = session.get(AgentConfigSnapshot, agent.active_config_snapshot_id)
        if snapshot is None:
            return None
        config = snapshot.config_snapshot
        if not isinstance(config, AgentSoulConfig):
            return None
        dataset_ids = _dataset_ids(config)
        dataset_models = _dataset_models(session, app.tenant_id, dataset_ids)
        return snapshot.id, app.tenant_id, user_query_warmup_jobs(config, dataset_models)


def _dataset_ids(config: AgentSoulConfig) -> set[str]:
    ids: set[str] = set()
    for knowledge_set in config.knowledge.sets:
        if knowledge_set.query.mode != AgentKnowledgeQueryMode.USER_QUERY:
            continue
        for dataset in knowledge_set.datasets:
            dataset_id = (dataset.id or "").strip()
            if dataset_id:
                ids.add(dataset_id)
    return ids


def _dataset_models(session: Session, tenant_id: str, dataset_ids: Iterable[str]) -> dict[str, tuple[str, str]]:
    ids = list(dataset_ids)
    if not ids:
        return {}
    rows = session.scalars(
        select(Dataset).where(Dataset.tenant_id == tenant_id, Dataset.id.in_(ids))
    ).all()
    return {
        row.id: (row.embedding_model_provider, row.embedding_model)
        for row in rows
        if row.embedding_model_provider and row.embedding_model
    }


def _remember(tenant_id: str, jobs: list[tuple[str, str, str]]) -> bool:
    grouped: dict[tuple[str, str], set[str]] = {}
    for provider, model_name, text in jobs:
        grouped.setdefault((provider, model_name), set()).add(text)
    manager = ModelManager.for_tenant(tenant_id=tenant_id)
    ok = True
    for (provider, model_name), texts in grouped.items():
        try:
            model_instance = manager.get_model_instance(
                tenant_id=tenant_id,
                provider=provider,
                model_type=ModelType.TEXT_EMBEDDING,
                model=model_name,
            )
            cache = CacheEmbedding(model_instance)
            for text in texts:
                cache.remember_query(text)
        except Exception:
            logger.warning(
                "user query embedding warmup failed for %s/%s",
                provider,
                model_name,
                exc_info=True,
            )
            ok = False
    return ok

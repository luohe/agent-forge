"""Container-to-Node knowledge retrieval transport.

Mirrors :mod:`node_dify_tool_invoker` (决策 0: never execute in the container).
The container has no DB, no ``tenant_id`` and no embedding/reranking credentials,
so a knowledge search forwards the fully-serialized set configs (dataset ids,
retrieval controls, metadata filtering) plus the model-chosen ``set_name``/``query``
to the Node's internal tool-call endpoint, which re-derives the owning tenant from
the trusted ``apps`` row and runs ``InnerKnowledgeRetrievalService`` in-process.

Two modes, both on the same Node channel:

- :meth:`search` — a ``generated_query`` tool call: resolve one set by ``set_name``
  and retrieve on the model-composed ``query``.
- :meth:`eager` — the ``user_query`` sets, retrieved once at session entry with each
  set's fixed ``query.value`` and formatted into one prompt block.

The container never sends tenant identity; only ``app_id`` (already in its env).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

_TOOL_CALL_PATH = "nodes/apps/{app_id}/roles/{runtime_role}/internal/tool-call"

_PROVIDER_TYPE = "DATASET_RETRIEVAL"
_TOOL_NAME = "knowledge_base_search"


class NodeKnowledgeInvoker:
    """Forward a knowledge search/eager retrieval to the Node and return formatted text."""

    def __init__(
        self,
        *,
        node_url: str,
        app_id: str,
        runtime_role: str,
        instance_id: str,
        generation: int,
        token: str,
        attempts: int = 3,
        timeout_seconds: float = 120.0,
    ) -> None:
        self._url = f"{node_url.rstrip('/')}/{_TOOL_CALL_PATH.format(app_id=app_id, runtime_role=runtime_role)}"
        self._token = token
        self._instance_id = instance_id
        self._generation = generation
        self._attempts = attempts
        self._timeout_seconds = timeout_seconds

    async def search(self, descriptor: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
        """Resolve one generated-query set by ``set_name`` and return the SDK content contract."""
        return await self._post(
            tool_parameters={"set_name": args.get("set_name"), "query": args.get("query")},
            sets=descriptor.get("sets", []),
        )

    async def eager(self, eager_queries: list[dict[str, Any]]) -> str:
        """Retrieve every user-query set with its fixed ``query.value``; join into one prompt block."""
        blocks: list[str] = []
        for knowledge_set in eager_queries:
            query = (knowledge_set.get("query") or {}).get("value") if knowledge_set.get("query") else None
            if not query:
                continue
            result = await self._post(
                tool_parameters={"set_name": knowledge_set.get("name"), "query": query},
                sets=[knowledge_set],
            )
            text = _content_text(result)
            if text:
                blocks.append(text)
        return "\n\n".join(blocks)

    async def _post(self, *, tool_parameters: dict[str, Any], sets: list[dict[str, Any]]) -> dict[str, Any]:
        """POST one knowledge retrieval to the Node; returns its ``{"content":[...]}`` JSON."""
        payload: dict[str, Any] = {
            "provider_type": _PROVIDER_TYPE,
            "provider_id": _TOOL_NAME,
            "tool_name": _TOOL_NAME,
            "tool_parameters": tool_parameters,
            "sets": sets,
            # Identity for Node-side runner-token verification: no tenant_id.
            "instance_id": self._instance_id,
            "generation": self._generation,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        last_status: int | None = None
        for attempt in range(self._attempts):
            try:
                timeout = aiohttp.ClientTimeout(total=self._timeout_seconds)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(self._url, json=payload, headers=headers) as response:
                        last_status = response.status
                        if response.status < 300:
                            return await response.json()
                        if response.status < 500:
                            detail = await response.json(content_type=None)
                            return _error_result(f"knowledge retrieval rejected (HTTP {response.status}): {detail}")
            except (TimeoutError, aiohttp.ClientError):
                pass
            except Exception as exc:
                logger.warning("knowledge retrieval failed (%s): %s", last_status, exc)
                return _error_result(f"knowledge retrieval transport failure: {exc}")
            await asyncio.sleep(0.1 * (2**attempt))
        return _error_result(f"knowledge retrieval unreachable after {self._attempts} attempts (HTTP {last_status})")


def _content_text(result: dict[str, Any]) -> str:
    """Extract the joined text from a ``{"content":[...]}`` SDK result."""
    content = result.get("content") if isinstance(result, dict) else None
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            parts.append(str(item.get("text", "")))
    return "\n\n".join(part for part in parts if part)


def _error_result(message: str) -> dict[str, Any]:
    """An ``is_error`` result mirrors how the SDK reports an errant tool outcome."""
    return {"content": [{"type": "text", "text": message}], "is_error": True}


__all__ = ["NodeKnowledgeInvoker"]
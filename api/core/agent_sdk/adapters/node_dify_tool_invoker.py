"""Container-to-Node Dify tool execution transport.

The container's ``@tool`` handlers never execute a Dify tool in place (决策 0):
credentials live in the backend, and the container has no DB or ``tenant_id``.
Instead each handler forwards the descriptor + call args to the Node's internal
tool-execution endpoint over the same Bearer control-plane channel the
``NodeCompletionReporter`` already uses.

Key boundary: the container does **not** send ``tenant_id``. It sends only
``app_id`` (already in the container's env); the Node re-derives the owning
tenant from the trusted ``apps`` row (``api-tenant-boundary`` — never trust a
caller-supplied tenant id).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

_TOOL_CALL_PATH = "nodes/apps/{app_id}/roles/{runtime_role}/internal/tool-call"


class NodeDifyToolInvoker:
    """Forward a Dify tool call to the Node and return the SDK content contract."""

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
        timeout_seconds: float = 60.0,
    ) -> None:
        self._url = f"{node_url.rstrip('/')}/{_TOOL_CALL_PATH.format(app_id=app_id, runtime_role=runtime_role)}"
        self._token = token
        self._instance_id = instance_id
        self._generation = generation
        self._attempts = attempts
        self._timeout_seconds = timeout_seconds

    async def __call__(
        self, descriptor: dict[str, Any], args: dict[str, Any], session_id: str | None = None
    ) -> dict[str, Any]:
        """Invoke one tool; returns the SDK ``{"content":[...]}`` (or ``is_error``) payload.

        ``session_id`` is optional and only carried so the Node can attribute a
        login-state tool call to the real requesting actor (same mechanism as the
        knowledge invoker). The container never sends ``tenant_id``.
        """
        payload: dict[str, Any] = {
            "provider_type": descriptor.get("provider_type"),
            "provider_id": descriptor.get("provider_id"),
            "tool_name": descriptor.get("tool_name"),
            "credential_ref_id": descriptor.get("credential_ref_id"),
            "tool_parameters": args,
            # Identity for Node-side runner-token verification (A1/B2): no tenant_id.
            "instance_id": self._instance_id,
            "generation": self._generation,
        }
        if session_id is not None:
            payload["session_id"] = session_id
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
                            return _error_result(f"tool execution rejected (HTTP {response.status}): {detail}")
            except (TimeoutError, aiohttp.ClientError):
                pass
            except Exception as exc:
                logger.warning("tool-call failed (%s): %s", last_status, exc)
                return _error_result(f"tool execution transport failure: {exc}")
            await asyncio.sleep(0.1 * (2**attempt))
        return _error_result(f"tool execution unreachable after {self._attempts} attempts (HTTP {last_status})")


def _error_result(message: str) -> dict[str, Any]:
    """An ``is_error`` result mirrors how the SDK reports an errant tool outcome."""
    return {"content": [{"type": "text", "text": message}], "is_error": True}

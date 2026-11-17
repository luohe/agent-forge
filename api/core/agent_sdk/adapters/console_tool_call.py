"""Console tool-call relay client — the Node's half of Phase 3.2 (agent-node-db-decouple).

The Node's ``internal/tool-call`` handler used to execute Dify tools against the
control-plane DB directly. It now forwards the descriptor + call args to
``POST /console/api/agent-nodes/tool-calls`` (CONTROL_TOKEN Bearer) and relays the
response; the console owns tenant re-derivation, ``ToolManager`` resolution,
login-forward context attachment, and knowledge retrieval.

Read failures are NOT fail-closed the way model bindings are: a relay outage maps
to a 200 ``is_error`` tool result so the calling model sees a bounded failure
instead of a hung session.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5.0
# Tool execution can legitimately run long (login-state exchange with retries,
# knowledge retrieval with reranking). Keep this comfortably above the tool
# timeout budget; the console is the only party that can cut a call short.
_CALL_TIMEOUT_SECONDS = 300.0
_WARMUP_TIMEOUT_SECONDS = 30.0
_MAX_CONCURRENT_CALLS = 16


class ToolCallRelayError(Exception):
    """The console endpoint was unreachable or returned a non-JSON body."""


class ConsoleToolCallClient:
    """Synchronous-transport relay wrapped for the Node's asyncio handlers."""

    def __init__(
        self,
        *,
        control_plane_url: str,
        control_token: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not control_plane_url:
            raise ValueError("AGENT_NODE_CONTROL_PLANE_URL is required for the tool-call relay")
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for the tool-call relay")
        base = control_plane_url.rstrip("/") + "/console/api/agent-nodes"
        self._tool_calls_url = f"{base}/tool-calls"
        self._warmup_url = f"{base}/embedding-warmup"
        self._event_report_url = f"{base}/event-report"
        self._headers = {"Authorization": f"Bearer {control_token}"}
        self._client = client or httpx.Client(
            trust_env=False,
            timeout=httpx.Timeout(
                connect=_CONNECT_TIMEOUT_SECONDS,
                read=_CALL_TIMEOUT_SECONDS,
                write=_CALL_TIMEOUT_SECONDS,
                pool=_CONNECT_TIMEOUT_SECONDS,
            ),
            limits=httpx.Limits(
                max_connections=_MAX_CONCURRENT_CALLS * 2,
                max_keepalive_connections=_MAX_CONCURRENT_CALLS,
            ),
        )
        self._semaphore = asyncio.Semaphore(_MAX_CONCURRENT_CALLS)

    async def execute(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """POST one tool call; return ``(status, parsed_body)`` verbatim for relaying."""
        async with self._semaphore:
            return await asyncio.to_thread(self._post_json, self._tool_calls_url, payload)

    async def execute_event_report(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """POST one App runtime event (T2 uplink); return ``(status, parsed_body)`` verbatim."""
        async with self._semaphore:
            return await asyncio.to_thread(self._post_json, self._event_report_url, payload)

    def _post_json(self, url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            response = self._client.post(url, json=payload, headers=self._headers)
        except httpx.HTTPError as error:
            raise ToolCallRelayError(f"control plane unreachable: {error}") from error
        try:
            body = response.json()
        except ValueError as error:
            raise ToolCallRelayError(f"control plane returned non-JSON body (status {response.status_code})") from error
        if not isinstance(body, dict):
            raise ToolCallRelayError(f"control plane returned unexpected body (status {response.status_code})")
        return response.status_code, body

    def trigger_embedding_warmup_sync(self, app_id: str) -> None:
        """Best-effort session-open warmup; failures stay local (log-only)."""
        try:
            response = self._client.post(
                self._warmup_url,
                json={"app_id": app_id},
                headers=self._headers,
                timeout=httpx.Timeout(_WARMUP_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
            )
            if response.status_code >= 400:
                logger.warning("embedding warmup rejected for app %s: status %s", app_id, response.status_code)
        except httpx.HTTPError as error:
            logger.warning("embedding warmup unreachable for app %s: %s", app_id, error)

    async def trigger_embedding_warmup(self, app_id: str) -> None:
        await asyncio.to_thread(self.trigger_embedding_warmup_sync, app_id)

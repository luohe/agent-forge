"""Authenticated Runner-to-Node completion callback for attachment claims."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from core.agent_sdk.application.runner.session_actor import MessageCompletion

logger = logging.getLogger(__name__)


class NodeCompletionReporter:
    """Retry completion delivery; the Node endpoint makes repeats idempotent."""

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
    ) -> None:
        self._url = (
            f"{node_url.rstrip('/')}/nodes/apps/{app_id}/roles/{runtime_role}/internal/completions"
        )
        self._instance_id = instance_id
        self._generation = generation
        self._token = token
        self._attempts = attempts

    async def __call__(self, completion: MessageCompletion) -> None:
        payload: dict[str, Any] = {
            "instance_id": self._instance_id,
            "generation": self._generation,
            "tenant_id": completion.tenant_id,
            "claim_id": completion.claim_id,
            "upload_ids": list(completion.upload_ids),
            "outcome": completion.outcome,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        for attempt in range(self._attempts):
            try:
                timeout = aiohttp.ClientTimeout(total=5)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(self._url, json=payload, headers=headers) as response:
                        if response.status < 300:
                            return
                        if response.status < 500:
                            raise RuntimeError(f"completion rejected with HTTP {response.status}")
            except (TimeoutError, aiohttp.ClientError):
                if attempt + 1 == self._attempts:
                    break
            await asyncio.sleep(0.1 * (2**attempt))
        logger.error(
            "Attachment completion delivery failed for session=%s claim=%s",
            completion.session_id,
            completion.claim_id,
        )

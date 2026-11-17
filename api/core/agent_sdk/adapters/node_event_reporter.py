"""Authenticated Runner-to-Node outbound reporter for App runtime events (T2).

Isomorphic to :class:`~core.agent_sdk.adapters.node_completion_reporter.NodeCompletionReporter`
(Bearer runner token, ``ClientTimeout(total=5)``, backoff ``0.1·2^n``), but for the
``POST /internal/event-report`` endpoint and returning a delivery verdict instead
of raising on a definitive rejection. The Node endpoint makes repeated delivery
idempotent (its Console hop applies an idempotent ``mark_unread``), so the Runner
may retry safely.

Retry policy (PRD F-6 / contract §6): only 5xx, timeout and connection errors are
retried (``attempts``); a 4xx — including the stale-instance ``409`` — is a
definitive "this event is obsolete" and returns ``False`` without retry.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp

from core.agent_sdk.application.runner.app_event_bus import AppRuntimeEvent

logger = logging.getLogger(__name__)


class NodeEventReporter:
    """Deliver one App event to the Node ``internal/event-report`` endpoint."""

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
        self._url = f"{node_url.rstrip('/')}/nodes/apps/{app_id}/roles/{runtime_role}/internal/event-report"
        self._instance_id = instance_id
        self._generation = generation
        self._token = token
        self._attempts = attempts

    async def report(self, event: AppRuntimeEvent, *, attempts: int | None = None) -> bool:
        """POST the envelope + runner identity; True iff delivered (2xx).

        ``attempts`` overrides the configured bound for a single-shot first
        attempt (the emitter awaits ``attempts=1`` for the T2-before-T1 ordering
        and hands any remaining retries to a background task).
        """
        payload: dict[str, Any] = {
            **event.model_dump(mode="json"),
            "instance_id": self._instance_id,
            "generation": self._generation,
        }
        headers = {"Authorization": f"Bearer {self._token}"}
        max_attempts = attempts if attempts is not None else self._attempts
        for attempt in range(max_attempts):
            try:
                timeout = aiohttp.ClientTimeout(total=5)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(self._url, json=payload, headers=headers) as response:
                        if response.status < 300:
                            return True
                        if response.status < 500:
                            # Definitive rejection (stale instance, bad identity, …):
                            # retrying an obsolete event is meaningless.
                            return False
            except (TimeoutError, aiohttp.ClientError):
                pass  # retryable — fall through to the backoff below
            if attempt + 1 < max_attempts:
                await asyncio.sleep(0.1 * (2**attempt))
        logger.error(
            "app event report failed for session=%s type=%s after %d attempt(s)",
            event.session_id,
            event.type,
            max_attempts,
        )
        return False

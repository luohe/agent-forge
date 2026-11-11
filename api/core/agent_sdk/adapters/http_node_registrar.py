"""HttpNodeRegistrar — registers node identity via the console API (ADR-1).

Replaces the retired ``PgNodeRegistrar``: the Node no longer holds control-plane
DB credentials, so registration travels as one authenticated HTTP call
(``POST /console/api/agent-nodes/register``, CONTROL_TOKEN Bearer). The console
performs the durable ``nodes`` upsert and the stale-instance sweep.

The Heartbeat runs on the aiohttp loop while ``httpx.Client`` is synchronous, so
each call is offloaded with ``asyncio.to_thread`` — the same pattern the DB
registrar used. Registration failures retry with a short backoff (console still
booting); persistent failure raises so the Node fails fast instead of serving
unregistered.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5.0
_REQUEST_TIMEOUT_SECONDS = 15.0
_MAX_REGISTER_ATTEMPTS = 3
_REGISTER_BACKOFF_SECONDS = 2.0


class NodeRegistrationError(Exception):
    """Registration with the console failed after all retries.

    ``transient`` marks failures the retry loop should attempt again (network
    errors, 5xx); 4xx are configuration faults and must fail fast.
    """

    def __init__(self, message: str, *, transient: bool = False) -> None:
        super().__init__(message)
        self.transient = transient


class HttpNodeRegistrar:
    """Implements the Heartbeat registrar protocol over the console register API."""

    def __init__(
        self,
        *,
        control_plane_url: str,
        control_token: str,
        client: httpx.Client | None = None,
        allowed_tenants: str | None = None,
        max_apps: int | None = None,
        display_name: str | None = None,
    ) -> None:
        if not control_plane_url:
            raise ValueError("AGENT_NODE_CONTROL_PLANE_URL is required for node registration")
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for node registration")
        self._register_url = control_plane_url.rstrip("/") + "/console/api/agent-nodes/register"
        self._headers = {"Authorization": f"Bearer {control_token}"}
        # Placement declaration (agent-node-placement FR-2): only present in the
        # payload when configured; the console treats absence as current behavior.
        self._placement: dict[str, str | int] = {}
        if allowed_tenants:
            self._placement["allowed_tenants"] = allowed_tenants
        if max_apps is not None:
            self._placement["max_apps"] = max_apps
        if display_name:
            self._placement["display_name"] = display_name
        # Node reaches the console on the internal network directly; proxies must
        # not intercept this hop (same stance as NodeHttpTransport).
        self._client = client or httpx.Client(
            trust_env=False,
            # httpx 要求 default 或四参全显式：default=read，connect 单独收紧。
            timeout=httpx.Timeout(_REQUEST_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
        )

    async def register(self, node_id: str, internal_url: str) -> None:
        """Register this node online; retry transient failures with backoff, then raise.

        Only network errors and 5xx count as transient. A 4xx is a config fault
        (bad token / bad request) — retrying changes nothing, so fail fast.
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                await asyncio.to_thread(self._register_once, node_id, internal_url)
                return
            except NodeRegistrationError as error:
                if not error.transient or attempt >= _MAX_REGISTER_ATTEMPTS:
                    raise
                await asyncio.sleep(_REGISTER_BACKOFF_SECONDS * attempt)

    def _register_once(self, node_id: str, internal_url: str) -> None:
        try:
            response = self._client.post(
                self._register_url,
                json={"node_id": node_id, "internal_url": internal_url, **self._placement},
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            raise NodeRegistrationError(f"console register unreachable: {error}", transient=True) from error
        if response.status_code in {200, 201, 204}:
            logger.info("node %s registered online with console", node_id)
            return
        raise NodeRegistrationError(
            f"console register rejected: status={response.status_code} body={response.text!r}",
            transient=response.status_code >= 500,
        )

"""HttpNodeRegistrar — registers the node's physical identity (contract §4.1).

agent-node-logical-binding inverts registration: the node now POSTs only its
bootstrap identity ``{physical_node_id, internal_url}`` — the former placement
declaration (``allowed_tenants`` / ``max_apps`` / ``display_name``) is gone,
owned by console-side management CRUD instead. The console binds/exposes the
business identity and returns the self-config shape the node folds into its
holder (§4.2); the parsed ``PulledSelfConfig`` is handed back so the caller
can seed the ``NodeSelfConfig`` holder on the startup fast path. A successful
registration with an unparseable body yields ``None`` — a subsequent console
push converges it (A 方案下发).

The Heartbeat runs on the aiohttp loop while ``httpx.Client`` is synchronous,
so each call is offloaded with ``asyncio.to_thread`` — the same pattern the DB
registrar used. Registration failures retry with a short backoff (console
still booting); persistent failure raises so the Node fails fast instead of
serving unregistered.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from core.agent_sdk.adapters.http_node_config_pull import PulledSelfConfig, parse_self_config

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
    ) -> None:
        if not control_plane_url:
            raise ValueError("AGENT_NODE_CONTROL_PLANE_URL is required for node registration")
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for node registration")
        self._register_url = control_plane_url.rstrip("/") + "/console/api/agent-nodes/register"
        self._headers = {"Authorization": f"Bearer {control_token}"}
        # Node reaches the console on the internal network directly; proxies must
        # not intercept this hop (same stance as NodeHttpTransport).
        self._client = client or httpx.Client(
            trust_env=False,
            # httpx 要求 default 或四参全显式：default=read，connect 单独收紧。
            timeout=httpx.Timeout(_REQUEST_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
        )

    async def register(self, physical_node_id: str, internal_url: str) -> PulledSelfConfig | None:
        """Register this node online; retry transient failures with backoff, then raise.

        Only network errors and 5xx count as transient. A 4xx is a config fault
        (bad token / bad request) — retrying changes nothing, so fail fast.
        On success returns the parsed self-config from the response body, or
        ``None`` when no parseable config came back (a console push converges).
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                return await asyncio.to_thread(self._register_once, physical_node_id, internal_url)
            except NodeRegistrationError as error:
                if not error.transient or attempt >= _MAX_REGISTER_ATTEMPTS:
                    raise
                await asyncio.sleep(_REGISTER_BACKOFF_SECONDS * attempt)

    def _register_once(self, physical_node_id: str, internal_url: str) -> PulledSelfConfig | None:
        try:
            response = self._client.post(
                self._register_url,
                json={"physical_node_id": physical_node_id, "internal_url": internal_url},
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            raise NodeRegistrationError(f"console register unreachable: {error}", transient=True) from error
        if response.status_code in {200, 201, 204}:
            logger.info("node %s registered online with console", physical_node_id)
            if response.status_code != 200:
                return None
            try:
                return parse_self_config(response.json())
            except ValueError:  # JSONDecodeError ⊂ ValueError；覆盖 parse 校验失败
                logger.warning(
                    "console register returned an unparseable body (console push will converge): %r",
                    response.text,
                )
                return None
        raise NodeRegistrationError(
            f"console register rejected: status={response.status_code} body={response.text!r}",
            transient=response.status_code >= 500,
        )

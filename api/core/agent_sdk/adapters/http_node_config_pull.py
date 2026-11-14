"""NodeConfigPuller — pulls the node's self-config from the console (ADR-2).

agent-node-logical-binding (infra TRD §3): ``GET /console/api/agent-nodes/
self-config?physical_node_id=X`` (CONTROL_TOKEN Bearer) returns the node's
business binding — ``bound`` / ``logical_node_id`` / ``service_state`` /
``platform_config`` (contract §4.2). The console is the source of truth; the
node keeps only an in-memory copy of the last successful pull.

ADR-2 failure stance: a node whose console is unreachable keeps serving on its
cached config, so ``pull()`` never raises. Network errors, non-200 responses
and malformed bodies are logged and degrade to ``None``; the caller simply
keeps its existing snapshot.

Follows the same client pattern as ``HttpNodeRegistrar``: synchronous
``httpx.Client`` offloaded with ``asyncio.to_thread``, direct internal-network
hop (``trust_env=False``).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5.0
_REQUEST_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class PulledSelfConfig:
    """One self-config snapshot from register / self-config (contract §4.2).

    ``bound=False`` responses carry no binding fields; ``platform_config`` is
    the platform-level config block the node applies (model-proxy limits, SSRF,
    plugin daemon, workspace / layer sizes — infra TRD §5).
    """

    bound: bool = False
    logical_node_id: str | None = None
    service_state: str | None = None
    platform_config: dict[str, Any] | None = None


def parse_self_config(payload: Any) -> PulledSelfConfig:
    """Parse a self-config response body; unknown fields are ignored (§4.1)."""
    if not isinstance(payload, dict):
        raise ValueError("self-config payload must be a JSON object")
    if payload.get("bound") is not True:
        return PulledSelfConfig(bound=False)
    logical_node_id = payload.get("logical_node_id")
    service_state = payload.get("service_state")
    platform_config = payload.get("platform_config")
    return PulledSelfConfig(
        bound=True,
        logical_node_id=logical_node_id if isinstance(logical_node_id, str) else None,
        service_state=service_state if isinstance(service_state, str) else None,
        platform_config=platform_config if isinstance(platform_config, dict) else None,
    )


class NodeConfigPuller:
    """Periodic self-config pull client for one physical node."""

    def __init__(
        self,
        *,
        control_plane_url: str,
        control_token: str,
        physical_node_id: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not control_plane_url:
            raise ValueError("AGENT_NODE_CONTROL_PLANE_URL is required for config pull")
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for config pull")
        if not physical_node_id:
            raise ValueError("physical_node_id is required for config pull")
        self._self_config_url = control_plane_url.rstrip("/") + "/console/api/agent-nodes/self-config"
        self._params = {"physical_node_id": physical_node_id}
        self._headers = {"Authorization": f"Bearer {control_token}"}
        # Node reaches the console on the internal network directly; proxies must
        # not intercept this hop (same stance as the registrar / NodeHttpTransport).
        self._client = client or httpx.Client(
            trust_env=False,
            timeout=httpx.Timeout(_REQUEST_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
        )

    async def pull(self) -> PulledSelfConfig | None:
        """Fetch the latest self-config; ``None`` = keep the cached snapshot."""
        try:
            return await asyncio.to_thread(self._pull_once)
        except httpx.HTTPError as error:
            logger.warning("self-config pull unreachable: %s", error)
            return None

    def _pull_once(self) -> PulledSelfConfig | None:
        response = self._client.get(self._self_config_url, params=self._params, headers=self._headers)
        if response.status_code != 200:
            logger.warning(
                "self-config pull rejected: status=%s body=%r",
                response.status_code,
                response.text,
            )
            return None
        try:
            return parse_self_config(response.json())
        except ValueError:
            # JSONDecodeError 是 ValueError 子类；parse_self_config 的校验失败同样落到这一支。
            logger.warning("self-config pull returned an unparseable body: %r", response.text)
            return None

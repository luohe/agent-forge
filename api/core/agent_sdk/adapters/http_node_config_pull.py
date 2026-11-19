"""Self-config payload contract shared by register and self-config push (A 方案下发).

The node no longer pulls self-config — the console pushes it (``POST
/nodes/self-config``) and the register response carries it at startup. This
module keeps only the parsed payload shape both channels fold into
``NodeSelfConfig.apply_pull``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PulledSelfConfig:
    """One self-config snapshot from register / self-config push (contract §4.2).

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

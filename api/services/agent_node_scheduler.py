"""AgentNodeScheduler — picks a healthy App node for a new instance (Task 10).

Reads node water-marks from the Task 3 Redis state (live nodes only, decided by
heartbeat TTL) and applies the protection line: any node under
``DISK_PROTECTION_LINE_PCT`` free disk is skipped so a nearly-full node is never
scheduled onto. Among the eligible nodes the one with the most free disk wins.
``NoAvailableNode`` is raised when nothing qualifies, so the control plane can
surface a 409 instead of binding to an unusable node.
"""

from __future__ import annotations

from typing import Protocol

from core.agent_sdk.adapters.redis_runtime_state import NodeResource

# Below this free-disk percentage a node is "protected" and never scheduled onto.
DISK_PROTECTION_LINE_PCT = 10.0


class NoAvailableNode(Exception):  # noqa: N818
    """No online node is above the protection line to place a new instance on.

    Raised so the control plane maps it to 409; the domain name is asserted by
    name in tests, so the ``Error`` suffix convention is waived (as with the
    other AppInstance* faults).
    """


class _RedisStateLike(Protocol):
    def get_online_nodes(self) -> list[NodeResource]: ...


class AgentNodeScheduler:
    """Selects the healthiest eligible node from the live-node water-marks."""

    def __init__(self, *, redis_state: _RedisStateLike, protection_line_pct: float = DISK_PROTECTION_LINE_PCT) -> None:
        self._redis_state = redis_state
        self._protection_line = protection_line_pct

    def pick_node(self) -> NodeResource:
        """Return the eligible node with the most free disk, or raise NoAvailableNode."""
        online = self._redis_state.get_online_nodes()
        eligible = [node for node in online if node.disk_free_pct >= self._protection_line]
        if not eligible:
            raise NoAvailableNode("no online node above the disk protection line")
        return max(eligible, key=lambda node: node.disk_free_pct)

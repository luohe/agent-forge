"""Tests for AgentNodeScheduler (Task 10): protected-line node selection.

Fakes the Task 3 Redis state so node water-marks are deterministic. The
scheduler must skip nodes under the disk protection line (10% free) and pick the
healthiest remaining candidate; when none qualify it raises ``NoAvailableNode``.
"""

from __future__ import annotations

import pytest

from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from services.agent_node_scheduler import AgentNodeScheduler, NoAvailableNode


class _FakeRedis:
    def __init__(self, online: list[NodeResource]) -> None:
        self._online = online

    def get_online_nodes(self) -> list[NodeResource]:
        return self._online


def test_scheduler_skips_protected_nodes() -> None:
    redis = _FakeRedis(
        [
            NodeResource(node_id="node-a", disk_free_pct=5.0),  # < 10% -> protected, skipped
            NodeResource(node_id="node-b", disk_free_pct=60.0),
        ]
    )
    picked = AgentNodeScheduler(redis_state=redis).pick_node()
    assert picked.node_id == "node-b"


def test_scheduler_picks_most_free_among_eligible() -> None:
    redis = _FakeRedis(
        [
            NodeResource(node_id="node-a", disk_free_pct=30.0),
            NodeResource(node_id="node-b", disk_free_pct=80.0),
            NodeResource(node_id="node-c", disk_free_pct=55.0),
        ]
    )
    picked = AgentNodeScheduler(redis_state=redis).pick_node()
    assert picked.node_id == "node-b"


def test_scheduler_raises_when_all_protected() -> None:
    redis = _FakeRedis([NodeResource(node_id="node-a", disk_free_pct=2.0)])
    with pytest.raises(NoAvailableNode):
        AgentNodeScheduler(redis_state=redis).pick_node()


def test_scheduler_raises_when_no_online_nodes() -> None:
    redis = _FakeRedis([])
    with pytest.raises(NoAvailableNode):
        AgentNodeScheduler(redis_state=redis).pick_node()

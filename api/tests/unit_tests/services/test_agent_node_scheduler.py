"""Tests for AgentNodeScheduler (Task 10): protected-line node selection.

Fakes the Task 3 Redis state so node water-marks are deterministic. The
scheduler must skip nodes under the disk protection line (10% free) and pick the
healthiest remaining candidate; when none qualify it raises ``NoAvailableNode``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from core.agent_sdk.adapters.redis_runtime_state import NodeResource
from models.agent_app_instance import Node, NodeStatus
from services.agent_node_scheduler import AgentNodeScheduler, NoAvailableNode, PgNodeScheduler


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


# --- PgNodeScheduler: sync selection from the nodes table (Task 8/9 wiring) ---


@pytest.fixture
def node_session_factory():
    engine = create_engine("sqlite://")
    Node.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


def _seed_node(session_factory, node_id, *, status, internal_url="http://10.0.0.1:8100"):
    with session_factory() as session:
        session.add(Node(node_id=node_id, internal_url=internal_url, status=status))
        session.commit()


def test_pg_scheduler_picks_online_node(node_session_factory) -> None:
    _seed_node(node_session_factory, "node-a", status=NodeStatus.ONLINE)
    picked = PgNodeScheduler(session_factory=node_session_factory).pick_node()
    assert picked.node_id == "node-a"
    assert picked.internal_url == "http://10.0.0.1:8100"


def test_pg_scheduler_skips_offline_node(node_session_factory) -> None:
    _seed_node(node_session_factory, "node-off", status=NodeStatus.OFFLINE)
    with pytest.raises(NoAvailableNode):
        PgNodeScheduler(session_factory=node_session_factory).pick_node()


def test_pg_scheduler_raises_when_no_nodes(node_session_factory) -> None:
    with pytest.raises(NoAvailableNode):
        PgNodeScheduler(session_factory=node_session_factory).pick_node()

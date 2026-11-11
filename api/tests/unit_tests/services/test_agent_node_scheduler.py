"""Tests for PgNodeScheduler: sync selection from the nodes table.

AgentNodeScheduler (the Redis water-mark picker) was deleted by
agent-node-placement (ADR-3 decision 5); only the legacy-fallback PG scheduler
remains.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from models.agent_app_instance import Node, NodeStatus
from services.agent_node_scheduler import NoAvailableNode, PgNodeScheduler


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

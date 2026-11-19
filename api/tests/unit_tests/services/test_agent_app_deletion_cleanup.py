"""Unit tests for the app-deletion runtime drain (保障删除完成)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from libs.datetime_utils import naive_utc_now
from models.agent_app_instance import (
    AgentAppInstance,
    AgentWorkspaceBackupSnapshot,
    AppInstanceStatus,
    Node,
)
from services import agent_app_deletion_cleanup as drain_mod
from services.agent_app_deletion_cleanup import (
    mark_app_instances_deleting,
    reconcile_deleting_app_instances,
)


@pytest.fixture()
def factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Node.__table__.create(engine)
    AgentAppInstance.__table__.create(engine)
    AgentWorkspaceBackupSnapshot.__table__.create(engine)
    return sessionmaker(bind=engine, class_=Session)


@pytest.fixture()
def session_low_oss(monkeypatch):
    monkeypatch.setattr(drain_mod, "jdcloud_oss_configured", lambda: False)


@pytest.fixture(autouse=True)
def _wire_session(monkeypatch, factory):
    monkeypatch.setattr(drain_mod.session_factory, "create_session", factory)


def _seed_instance(factory, *, app_id="app-1", node_id="node-a", status=AppInstanceStatus.READY, role=RuntimeRole.PREVIEW, age_seconds=0):
    with factory() as s:
        inst = AgentAppInstance(
            app_id=app_id,
            tenant_id="tenant-1",
            runtime_role=role,
            node_id=node_id,
            status=status,
            generation=3,
            local_data_path=f"/data/{role.value}/{app_id}",
            updated_at=naive_utc_now() - timedelta(seconds=age_seconds),
        )
        s.add(inst)
        s.commit()
        return inst.id


def test_mark_app_instances_deleting(factory):
    ready_id = _seed_instance(factory, app_id="app-1", status=AppInstanceStatus.READY)
    run_id = _seed_instance(factory, app_id="app-1", role=RuntimeRole.PUBLISHED, status=AppInstanceStatus.RUNNING)
    deleting_id = _seed_instance(factory, app_id="app-2", status=AppInstanceStatus.DELETING)
    with factory() as s:
        marked = mark_app_instances_deleting("app-1", session=s)
        s.commit()
    assert marked == 2
    with factory() as s:
        assert s.get(AgentAppInstance, ready_id).status == AppInstanceStatus.DELETING
        assert s.get(AgentAppInstance, run_id).status == AppInstanceStatus.DELETING
        assert s.get(AgentAppInstance, deleting_id).status == AppInstanceStatus.DELETING


def test_reconcile_empty_returns_zero(factory, session_low_oss):
    assert reconcile_deleting_app_instances() == 0


def test_reconcile_finalizes_unbound_node(factory, session_low_oss):
    inst_id = _seed_instance(factory, status=AppInstanceStatus.DELETING)
    with factory() as s:
        s.add(AgentWorkspaceBackupSnapshot(id=1, node_id="node-a", app_id="app-1", runtime_role=RuntimeRole.PREVIEW, snapshot_key="k1", size_bytes=1, taken_at=naive_utc_now()))
        s.commit()
    assert reconcile_deleting_app_instances() == 1
    with factory() as s:
        assert s.get(AgentAppInstance, inst_id) is None
        assert s.query(AgentWorkspaceBackupSnapshot).filter_by(app_id="app-1").count() == 0


def test_reconcile_destroys_and_finalizes_reachable_node(factory, session_low_oss, monkeypatch):
    with factory() as s:
        s.add(Node(node_id="node-a", internal_url="http://node-a:8100"))
        s.commit()
    inst_id = _seed_instance(factory, status=AppInstanceStatus.DELETING)
    client = MagicMock()
    monkeypatch.setattr(drain_mod, "_new_node_client", lambda url: client)
    assert reconcile_deleting_app_instances() == 1
    assert client.destroy.call_count == 1
    with factory() as s:
        assert s.get(AgentAppInstance, inst_id) is None


def test_reconcile_skips_unreachable_node_within_age(factory, session_low_oss, monkeypatch):
    with factory() as s:
        s.add(Node(node_id="node-a", internal_url="http://node-a:8100"))
        s.commit()
    inst_id = _seed_instance(factory, status=AppInstanceStatus.DELETING, age_seconds=0)
    client = MagicMock()
    client.destroy.side_effect = RuntimeError("node down")
    monkeypatch.setattr(drain_mod, "_new_node_client", lambda url: client)
    assert reconcile_deleting_app_instances() == 0
    with factory() as s:
        assert s.get(AgentAppInstance, inst_id) is not None


def test_reconcile_finalizes_unreachable_node_past_age(factory, session_low_oss, monkeypatch):
    with factory() as s:
        s.add(Node(node_id="node-a", internal_url="http://node-a:8100"))
        s.commit()
    inst_id = _seed_instance(factory, status=AppInstanceStatus.DELETING, age_seconds=7200)
    client = MagicMock()
    client.destroy.side_effect = RuntimeError("node down")
    monkeypatch.setattr(drain_mod, "_new_node_client", lambda url: client)
    assert reconcile_deleting_app_instances(max_age_seconds=3600) == 1
    with factory() as s:
        assert s.get(AgentAppInstance, inst_id) is None


def test_reconcile_scoped_to_app_id(factory, session_low_oss, monkeypatch):
    with factory() as s:
        s.add(Node(node_id="node-a", internal_url="http://node-a:8100"))
        s.commit()
    a1 = _seed_instance(factory, app_id="app-1", status=AppInstanceStatus.DELETING)
    a2 = _seed_instance(factory, app_id="app-2", status=AppInstanceStatus.DELETING)
    monkeypatch.setattr(drain_mod, "_new_node_client", lambda url: MagicMock())
    assert reconcile_deleting_app_instances(app_id="app-1") == 1
    with factory() as s:
        assert s.get(AgentAppInstance, a1) is None
        assert s.get(AgentAppInstance, a2) is not None

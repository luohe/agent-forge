"""Schema-level tests for App container runtime metadata models.

These tests protect the data contract from
``docs/action/需求开发/03-TRD/claude-agent-sdk-client-migration-data.md``:
PostgreSQL only stores lightweight App-instance and node metadata. Session
bodies, tool results, and high-frequency volatile fields (heartbeat, storage,
runtime url) never become columns; they live in Redis or the node local disk.
"""

from sqlalchemy import inspect

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from models.agent_app_instance import (
    AgentAppInstance,
    AppInstanceStatus,
    Node,
    NodeStatus,
)


def test_instance_metadata_only_and_unique_app_role():
    cols = {c.key for c in inspect(AgentAppInstance).columns}
    # Volatile / body fields must NOT be columns (they belong to Redis or node disk).
    # Mirrors the volatile set named in the data TRD: heartbeat_at, storage_bytes,
    # last_active_at, runtime_url, current model — plus session-body fields.
    assert {
        "prompt",
        "answer",
        "transcript",
        "storage_bytes",
        "heartbeat_at",
        "last_active_at",
        "runtime_url",
        "model",
        "current_model",
    }.isdisjoint(cols)
    # Required metadata columns are present.
    assert {
        "id",
        "app_id",
        "tenant_id",
        "runtime_role",
        "node_id",
        "status",
        "generation",
        "container_id",
        "local_data_path",
        "applied_config_source_kind",
        "applied_config_source_id",
        "applied_config_fingerprint",
    } <= cols
    unique_constraints = {
        tuple(column.name for column in constraint.columns)
        for constraint in AgentAppInstance.__table__.constraints
        if constraint.__class__.__name__ == "UniqueConstraint"
    }
    assert ("app_id", "runtime_role") in unique_constraints
    assert not any(column.name == "app_id" and column.unique for column in inspect(AgentAppInstance).columns)
    assert AppInstanceStatus.INITIALIZING.value == "initializing"
    assert {role.value for role in RuntimeRole} == {"preview", "published"}
    node_cols = {c.key for c in inspect(Node).columns}
    assert {"node_id", "internal_url", "status"} <= node_cols


def test_instance_status_enum_values():
    assert {s.value for s in AppInstanceStatus} == {
        "initializing",
        "ready",
        "running",
        "stopped",
        "unavailable",
        "maintenance",
        "deleting",
    }


def test_node_status_enum_values():
    assert {s.value for s in NodeStatus} == {"online", "offline"}


def test_generation_is_bigint():
    from sqlalchemy import BigInteger

    generation_col = inspect(AgentAppInstance).columns["generation"]
    assert isinstance(generation_col.type, BigInteger)


def test_expected_indexes_exist():
    index_col_sets = {tuple(c.name for c in idx.columns) for idx in AgentAppInstance.__table__.indexes}
    # (tenant_id, node_id) composite index for per-node / per-tenant lookup.
    assert ("tenant_id", "node_id") in index_col_sets
    # (status) index for maintenance scans of unavailable/deleting instances.
    assert ("status",) in index_col_sets
    assert ("tenant_id", "app_id", "runtime_role", "status") in index_col_sets


def test_node_primary_key_is_node_id():
    pk_cols = {c.name for c in inspect(Node).primary_key}
    assert pk_cols == {"node_id"}


def test_container_id_is_nullable():
    columns = inspect(AgentAppInstance).columns
    for name in (
        "container_id",
        "applied_config_source_kind",
        "applied_config_source_id",
        "applied_config_fingerprint",
    ):
        assert columns[name].nullable is True
    for name in ("app_id", "tenant_id", "runtime_role", "node_id", "status", "generation", "local_data_path"):
        assert columns[name].nullable is False, f"{name} must be NOT NULL"

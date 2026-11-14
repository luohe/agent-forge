"""Migration test for agent-node-logical-binding (c4d1a9e2f5b3).

Covers: the four new ``nodes`` columns (physical_node_id / service_state /
deployment_enabled / last_seen), their defaults on existing rows, and the
``uq_nodes_physical_node_id`` unique index (one physical -> one logical; many
NULLs allowed for unbound logical nodes).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.exc import IntegrityError

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "migrations/versions/2026_11_14_1000-c4d1a9e2f5b3_agent_node_logical_binding.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("agent_node_logical_binding", _MIGRATION_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load migration module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_pre_upgrade_schema(engine: sa.Engine) -> None:
    metadata = sa.MetaData()
    sa.Table(
        "nodes",
        metadata,
        sa.Column("node_id", sa.String(255), nullable=False),
        sa.Column("internal_url", sa.String(255), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'offline'")),
        sa.Column("allowed_tenants", sa.String(1024), nullable=False, server_default=sa.text("''")),
        sa.Column("max_apps", sa.Integer(), nullable=True),
        sa.Column("display_name", sa.String(255), nullable=True),
        sa.PrimaryKeyConstraint("node_id", name="node_pkey"),
    )
    metadata.create_all(engine)


def _seed_nodes(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO nodes (node_id, internal_url) VALUES ('logical-1', 'http://10.0.0.1:8100')")
        )
        connection.execute(
            sa.text("INSERT INTO nodes (node_id, internal_url) VALUES ('logical-2', 'http://10.0.0.2:8100')")
        )


def _run_migration_step(module: object, engine: sa.Engine, step_name: str) -> None:
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        operations = Operations(context)
        original_op = module.op
        module.op = operations
        try:
            getattr(module, step_name)()
        finally:
            module.op = original_op


def test_upgrade_adds_columns_with_defaults() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_nodes(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    inspector = sa.inspect(engine)
    node_columns = {column["name"]: column for column in inspector.get_columns("nodes")}
    assert node_columns["physical_node_id"]["nullable"] is True
    assert node_columns["service_state"]["nullable"] is False
    assert node_columns["deployment_enabled"]["nullable"] is False
    assert node_columns["last_seen"]["nullable"] is True

    # Existing rows keep today's behavior: unbound / serving / placeable.
    with engine.begin() as connection:
        rows = connection.execute(
            sa.text(
                "SELECT node_id, physical_node_id, service_state, deployment_enabled, last_seen "
                "FROM nodes ORDER BY node_id"
            )
        ).all()
    assert [(r.node_id, r.physical_node_id, r.service_state, r.deployment_enabled, r.last_seen) for r in rows] == [
        ("logical-1", None, "serving", 1, None),
        ("logical-2", None, "serving", 1, None),
    ]


def test_unique_index_enforces_one_physical_per_logical_but_allows_many_nulls() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_nodes(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    with engine.begin() as connection:
        # Many NULLs (unbound logical nodes) are fine.
        connection.execute(sa.text("INSERT INTO nodes (node_id) VALUES ('logical-3')"))
        # Bind logical-1 to physical-1.
        connection.execute(
            sa.text("UPDATE nodes SET physical_node_id = 'physical-1' WHERE node_id = 'logical-1'")
        )
        # A second logical node cannot bind the same physical.
        with pytest.raises(IntegrityError):
            connection.execute(
                sa.text("UPDATE nodes SET physical_node_id = 'physical-1' WHERE node_id = 'logical-2'")
            )


def test_downgrade_drops_columns_and_index() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_nodes(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")
    _run_migration_step(module, engine, "downgrade")

    inspector = sa.inspect(engine)
    node_columns = {column["name"] for column in inspector.get_columns("nodes")}
    assert "physical_node_id" not in node_columns
    assert "service_state" not in node_columns
    assert "deployment_enabled" not in node_columns
    assert "last_seen" not in node_columns

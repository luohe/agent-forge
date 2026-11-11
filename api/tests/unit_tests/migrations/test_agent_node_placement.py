"""Migration test for agent-node-placement (b2c3d4e5f6a7).

Covers: placement columns on ``nodes``, creation of the
``agent_app_node_bindings`` table, and the preview-first backfill from
existing ``agent_app_instances`` rows (ADR-3 decision 2).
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
    / "migrations/versions/2026_11_12_1000-b2c3d4e5f6a7_agent_node_placement.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("agent_node_placement", _MIGRATION_PATH)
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
        sa.Column("internal_url", sa.String(255), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'ONLINE'")),
        sa.PrimaryKeyConstraint("node_id", name="node_pkey"),
    )
    sa.Table(
        "agent_app_instances",
        metadata,
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("app_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(255), nullable=False),
        sa.Column("runtime_role", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("id", name="agent_app_instance_pkey"),
    )
    metadata.create_all(engine)


def _insert_instance(connection: sa.Connection, *, instance_id: str, app_id: str, node_id: str, runtime_role: str) -> None:
    connection.execute(
        sa.text(
            "INSERT INTO agent_app_instances (id, app_id, tenant_id, node_id, runtime_role) "
            "VALUES (:id, :app_id, 'tenant-1', :node_id, :runtime_role)"
        ),
        {"id": instance_id, "app_id": app_id, "node_id": node_id, "runtime_role": runtime_role},
    )


def _seed_instances(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text("INSERT INTO nodes (node_id, internal_url) VALUES ('node-1', 'http://10.0.0.1:8100')")
        )
        # app-1: preview + published disagree -> preview node wins the binding.
        _insert_instance(connection, instance_id="i-1", app_id="app-1", node_id="node-1", runtime_role="preview")
        _insert_instance(connection, instance_id="i-2", app_id="app-1", node_id="node-9", runtime_role="published")
        # app-2: published only -> published node backfills.
        _insert_instance(connection, instance_id="i-3", app_id="app-2", node_id="node-2", runtime_role="published")
        # app-3 has no instance rows and must stay unbound.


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


def test_upgrade_adds_placement_columns_and_backfills_preview_first() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_instances(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    inspector = sa.inspect(engine)
    node_columns = {column["name"]: column for column in inspector.get_columns("nodes")}
    assert node_columns["allowed_tenants"]["nullable"] is False
    assert node_columns["max_apps"]["nullable"] is True
    assert node_columns["display_name"]["nullable"] is True

    assert inspector.has_table("agent_app_node_bindings")
    binding_columns = {column["name"] for column in inspector.get_columns("agent_app_node_bindings")}
    assert binding_columns == {"app_id", "tenant_id", "node_id", "created_at"}

    with engine.begin() as connection:
        rows = connection.execute(
            sa.text("SELECT app_id, tenant_id, node_id FROM agent_app_node_bindings ORDER BY app_id")
        ).all()
        # preview wins for app-1; published-only app-2 backfills; app-3 stays unbound.
        assert [(row.app_id, row.tenant_id, row.node_id) for row in rows] == [
            ("app-1", "tenant-1", "node-1"),
            ("app-2", "tenant-1", "node-2"),
        ]

        # app_id primary key enforces one binding per app.
        with pytest.raises(IntegrityError):
            connection.execute(
                sa.text(
                    "INSERT INTO agent_app_node_bindings (app_id, tenant_id, node_id) "
                    "VALUES ('app-1', 'tenant-1', 'node-3')"
                )
            )


def test_upgrade_backfill_is_idempotent() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_instances(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    # Simulate a rerun of the backfill statements (e.g. ops rerun after a
    # partial failure): the NOT EXISTS anti-join must not raise nor duplicate.
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO agent_app_node_bindings (app_id, tenant_id, node_id, created_at) "
                "SELECT i.app_id, i.tenant_id, i.node_id, CURRENT_TIMESTAMP FROM agent_app_instances i "
                "WHERE i.runtime_role = 'preview' "
                "AND NOT EXISTS (SELECT 1 FROM agent_app_node_bindings b WHERE b.app_id = i.app_id)"
            )
        )

    with engine.begin() as connection:
        count = connection.execute(sa.text("SELECT COUNT(*) FROM agent_app_node_bindings")).scalar_one()
    assert count == 2


def test_downgrade_drops_binding_table_and_placement_columns() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _seed_instances(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")
    _run_migration_step(module, engine, "downgrade")

    inspector = sa.inspect(engine)
    assert not inspector.has_table("agent_app_node_bindings")
    node_columns = {column["name"] for column in inspector.get_columns("nodes")}
    assert "allowed_tenants" not in node_columns
    assert "max_apps" not in node_columns
    assert "display_name" not in node_columns

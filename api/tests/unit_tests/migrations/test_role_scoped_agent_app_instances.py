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
    / "migrations/versions/2026_09_08_1200-4a8d1f6c2b73_scope_agent_app_instances_by_runtime_role.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("scope_agent_app_instances_by_runtime_role", _MIGRATION_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load migration module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_pre_upgrade_schema(engine: sa.Engine) -> None:
    metadata = sa.MetaData()
    sa.Table(
        "agent_app_instances",
        metadata,
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("app_id", sa.String(36), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("node_id", sa.String(255), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("container_id", sa.String(255), nullable=True),
        sa.Column("local_data_path", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="agent_app_instance_pkey"),
        sa.UniqueConstraint("app_id", name="agent_app_instance_app_id_unique"),
        sa.Index("agent_app_instance_tenant_node_idx", "tenant_id", "node_id"),
        sa.Index("agent_app_instance_status_idx", "status"),
    )
    metadata.create_all(engine)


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


def _insert_legacy_instance(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO agent_app_instances "
                "(id, app_id, tenant_id, node_id, status, generation, container_id, local_data_path, "
                "created_at, updated_at) "
                "VALUES (:id, :app_id, :tenant_id, :node_id, :status, :generation, NULL, :local_data_path, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {
                "id": "instance-preview",
                "app_id": "app-1",
                "tenant_id": "tenant-1",
                "node_id": "node-1",
                "status": "ready",
                "generation": 3,
                "local_data_path": "/runtime/apps/app-1",
            },
        )


def test_upgrade_backfills_preview_and_preserves_legacy_path() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _insert_legacy_instance(engine)

    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    inspector = sa.inspect(engine)
    columns = {column["name"]: column for column in inspector.get_columns("agent_app_instances")}
    assert columns["runtime_role"]["nullable"] is False
    assert {
        "applied_config_source_kind",
        "applied_config_source_id",
        "applied_config_fingerprint",
    }.issubset(columns)
    unique_constraints = {
        tuple(constraint["column_names"]) for constraint in inspector.get_unique_constraints("agent_app_instances")
    }
    assert ("app_id", "runtime_role") in unique_constraints
    assert ("app_id",) not in unique_constraints

    with engine.begin() as connection:
        migrated = connection.execute(
            sa.text(
                "SELECT runtime_role, local_data_path, applied_config_source_kind, "
                "applied_config_source_id, applied_config_fingerprint "
                "FROM agent_app_instances WHERE id = 'instance-preview'"
            )
        ).one()
        assert tuple(migrated) == ("preview", "/runtime/apps/app-1", None, None, None)

        connection.execute(
            sa.text(
                "INSERT INTO agent_app_instances "
                "(id, app_id, tenant_id, runtime_role, node_id, status, generation, local_data_path, "
                "created_at, updated_at) VALUES "
                "('instance-published', 'app-1', 'tenant-1', 'published', 'node-1', 'ready', 0, "
                "'/runtime/apps/published/app-1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO agent_app_instances "
                    "(id, app_id, tenant_id, runtime_role, node_id, status, generation, local_data_path, "
                    "created_at, updated_at) VALUES "
                    "('instance-published-2', 'app-1', 'tenant-1', 'published', 'node-1', 'ready', 0, "
                    "'/runtime/apps/published/app-1-duplicate', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                )
            )


def test_downgrade_restores_app_unique_constraint_for_single_role() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _insert_legacy_instance(engine)
    module = _load_migration_module()

    _run_migration_step(module, engine, "upgrade")
    _run_migration_step(module, engine, "downgrade")

    inspector = sa.inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("agent_app_instances")}
    assert "runtime_role" not in columns
    assert "applied_config_fingerprint" not in columns
    unique_constraints = {
        tuple(constraint["column_names"]) for constraint in inspector.get_unique_constraints("agent_app_instances")
    }
    assert ("app_id",) in unique_constraints
    with engine.begin() as connection:
        assert (
            connection.execute(
                sa.text("SELECT local_data_path FROM agent_app_instances WHERE id = 'instance-preview'")
            ).scalar_one()
            == "/runtime/apps/app-1"
        )


def test_downgrade_rejects_apps_with_multiple_runtime_roles() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    _create_pre_upgrade_schema(engine)
    _insert_legacy_instance(engine)
    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO agent_app_instances "
                "(id, app_id, tenant_id, runtime_role, node_id, status, generation, local_data_path, "
                "created_at, updated_at) VALUES "
                "('instance-published', 'app-1', 'tenant-1', 'published', 'node-1', 'ready', 0, "
                "'/runtime/apps/published/app-1', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
        )

    with pytest.raises(RuntimeError, match="multiple runtime roles"):
        _run_migration_step(module, engine, "downgrade")

    assert "runtime_role" in {column["name"] for column in sa.inspect(engine).get_columns("agent_app_instances")}

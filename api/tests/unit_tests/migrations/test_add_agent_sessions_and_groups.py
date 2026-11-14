"""Migration test for add_agent_sessions_and_groups (7a2c9e1f4d5b).

The migration is purely additive: it creates the ``agent_sessions`` and
``agent_session_groups`` Catalog tables plus their indexes, and drops them on
downgrade. No backfill, no data copy.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

_MIGRATION_PATH = (
    Path(__file__).resolve().parents[3]
    / "migrations/versions/2026_11_15_1000-7a2c9e1f4d5b_add_agent_sessions_and_groups.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("add_agent_sessions_and_groups", _MIGRATION_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load migration module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def test_upgrade_creates_catalog_and_group_tables() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")

    inspector = sa.inspect(engine)
    assert inspector.has_table("agent_sessions")
    assert inspector.has_table("agent_session_groups")

    session_columns = {column["name"] for column in inspector.get_columns("agent_sessions")}
    assert {
        "id",
        "tenant_id",
        "app_id",
        "agent_id",
        "runtime_role",
        "lifecycle",
        "group_id",
        "unread",
        "auto_title",
        "custom_title",
        "effective_title",
        "normalized_effective_title",
        "revision",
        "last_activity_at",
        "created_at",
        "updated_at",
        "archived_at",
        "auto_archived",
        "transcript_status",
        "delete_started_at",
        "delete_last_error",
        "created_by_type",
        "created_by_id",
        "last_actor_type",
        "last_actor_id",
    } <= session_columns

    group_columns = {column["name"] for column in inspector.get_columns("agent_session_groups")}
    assert {
        "id",
        "tenant_id",
        "app_id",
        "runtime_role",
        "name",
        "normalized_name",
        "revision",
        "created_at",
        "updated_at",
        "created_by_type",
        "created_by_id",
        "last_actor_type",
        "last_actor_id",
    } <= group_columns

    session_indexes = {index["name"] for index in inspector.get_indexes("agent_sessions")}
    assert "agent_session_scope_lifecycle_activity_idx" in session_indexes
    assert "agent_session_scope_lifecycle_group_activity_idx" in session_indexes
    assert "agent_session_scope_lifecycle_title_idx" in session_indexes


def test_downgrade_drops_both_tables() -> None:
    engine = sa.create_engine("sqlite:///:memory:")
    module = _load_migration_module()
    _run_migration_step(module, engine, "upgrade")
    _run_migration_step(module, engine, "downgrade")

    inspector = sa.inspect(engine)
    assert not inspector.has_table("agent_sessions")
    assert not inspector.has_table("agent_session_groups")

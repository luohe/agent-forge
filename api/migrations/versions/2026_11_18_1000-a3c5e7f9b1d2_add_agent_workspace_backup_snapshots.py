"""add agent_workspace_backup_snapshots (cold-snapshot ledger, decision D4)

Revision ID: a3c5e7f9b1d2
Revises: c4d1a9e2f5b3
Create Date: 2026-11-18 10:00:00.000000

Authoritative metadata for Console-triggered node-level workspace backups. The
OSS object holds the payload; this table is the durable, queryable record so the
snapshot list can be served from the DB (survives app unbind/delete) instead of a
live OSS prefix listing. Node periodic-sweep snapshots are deliberately not
ledg book — they surface via OSS merge in the list path (decision D4).
"""

import sqlalchemy as sa
from alembic import op

import models
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

# revision identifiers, used by Alembic.
revision = "a3c5e7f9b1d2"
down_revision = "c4d1a9e2f5b3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_workspace_backup_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("node_id", sa.String(length=255), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column(
            "runtime_role",
            models.types.EnumText(RuntimeRole, length=32),
            server_default="preview",
            nullable=False,
        ),
        sa.Column("snapshot_key", sa.String(length=512), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("taken_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="agent_workspace_backup_snapshot_pkey"),
    )
    op.create_index(
        "agent_workspace_backup_snapshot_key_uq",
        "agent_workspace_backup_snapshots",
        ["snapshot_key"],
        unique=True,
    )
    op.create_index(
        "agent_workspace_backup_snapshot_app_role_idx",
        "agent_workspace_backup_snapshots",
        ["node_id", "app_id", "runtime_role", "taken_at"],
        unique=False,
    )
    op.create_index(
        "agent_workspace_backup_snapshot_node_taken_idx",
        "agent_workspace_backup_snapshots",
        ["node_id", "taken_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("agent_workspace_backup_snapshot_node_taken_idx", table_name="agent_workspace_backup_snapshots")
    op.drop_index("agent_workspace_backup_snapshot_app_role_idx", table_name="agent_workspace_backup_snapshots")
    op.drop_index("agent_workspace_backup_snapshot_key_uq", table_name="agent_workspace_backup_snapshots")
    op.drop_table("agent_workspace_backup_snapshots")

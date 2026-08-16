"""add agent sessions

Revision ID: c4b1e7a92d6f
Revises: 6f5a9c2d8e1b
Create Date: 2026-08-17 14:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

import models

revision = "c4b1e7a92d6f"
down_revision = "6f5a9c2d8e1b"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_sessions",
        sa.Column("sdk_session_id", sa.String(length=255), nullable=True),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("owner_type", sa.String(length=32), nullable=False),
        sa.Column("owner_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("title", sa.String(length=200), server_default="", nullable=False),
        sa.Column("storage_prefix", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="idle", nullable=False),
        sa.Column("runtime_owner", sa.String(length=255), nullable=True),
        sa.Column("owner_generation", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("owner_heartbeat_at", sa.DateTime(), nullable=True),
        sa.Column("input_cursor", sa.String(length=255), server_default="0-0", nullable=False),
        sa.Column("last_input_sequence", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("last_output_sequence", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("current_model", sa.String(length=255), nullable=True),
        sa.Column("last_config_snapshot_id", models.types.StringUUID(), nullable=True),
        sa.Column("last_error_category", sa.String(length=255), nullable=True),
        sa.Column("diagnostic_code", sa.String(length=255), nullable=True),
        sa.Column("last_active_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "agent_session_tenant_owner_agent_app_idx",
        "agent_sessions",
        ["tenant_id", "owner_type", "owner_id", "agent_id", "app_id", "deleted_at"],
    )
    op.create_index("agent_session_owner_heartbeat_idx", "agent_sessions", ["status", "owner_heartbeat_at"])
    op.create_index("agent_session_sdk_session_id_unique", "agent_sessions", ["sdk_session_id"], unique=True)


def downgrade():
    op.drop_index("agent_session_sdk_session_id_unique", table_name="agent_sessions")
    op.drop_index("agent_session_owner_heartbeat_idx", table_name="agent_sessions")
    op.drop_index("agent_session_tenant_owner_agent_app_idx", table_name="agent_sessions")
    op.drop_table("agent_sessions")

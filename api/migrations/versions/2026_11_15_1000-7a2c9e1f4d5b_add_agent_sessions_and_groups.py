"""add agent_sessions and agent_session_groups

Revision ID: 7a2c9e1f4d5b
Revises: d5e6f7a8b9c0
Create Date: 2026-11-15 10:00:00.000000

Agent Session Management Catalog (data TRD ``agent-session-management-data.md``).
``agent_sessions`` tracks management identity, lifecycle, title projection,
grouping, unread and delete-consistency state for one Claude Agent SDK session;
``agent_session_groups`` provides shared grouping within an app + runtime role
scope. The platform session ``id`` IS the SDK session id (varchar 255, no
binding/generation table). Messages/Transcript/Workspace are never stored here.
"""

import sqlalchemy as sa
from alembic import op

import models.types

# revision identifiers, used by Alembic.
revision = "7a2c9e1f4d5b"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_sessions",
        sa.Column("id", sa.String(length=255), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=True),
        sa.Column("runtime_role", sa.String(length=16), server_default="preview", nullable=False),
        sa.Column("lifecycle", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("group_id", models.types.StringUUID(), nullable=True),
        sa.Column("unread", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("auto_title", sa.String(length=255), nullable=True),
        sa.Column("custom_title", sa.String(length=255), nullable=True),
        sa.Column("effective_title", sa.String(length=255), nullable=False),
        sa.Column("normalized_effective_title", sa.String(length=255), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("auto_archived", sa.Boolean(), nullable=True),
        sa.Column("transcript_status", sa.String(length=16), server_default="available", nullable=False),
        sa.Column("delete_started_at", sa.DateTime(), nullable=True),
        sa.Column("delete_last_error", sa.String(length=512), nullable=True),
        sa.Column("created_by_type", sa.String(length=32), nullable=False),
        sa.Column("created_by_id", sa.String(length=255), nullable=False),
        sa.Column("last_actor_type", sa.String(length=32), nullable=True),
        sa.Column("last_actor_id", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name="agent_session_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", "runtime_role", "id", name="agent_session_scope_id_unique"),
    )
    op.create_index(
        "agent_session_scope_lifecycle_activity_idx",
        "agent_sessions",
        ["tenant_id", "app_id", "runtime_role", "lifecycle", "last_activity_at", "id"],
        unique=False,
    )
    op.create_index(
        "agent_session_scope_lifecycle_group_activity_idx",
        "agent_sessions",
        ["tenant_id", "app_id", "runtime_role", "lifecycle", "group_id", "last_activity_at", "id"],
        unique=False,
    )
    op.create_index(
        "agent_session_scope_lifecycle_title_idx",
        "agent_sessions",
        ["tenant_id", "app_id", "runtime_role", "lifecycle", "normalized_effective_title"],
        unique=False,
    )

    op.create_table(
        "agent_session_groups",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("runtime_role", sa.String(length=16), server_default="preview", nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("normalized_name", sa.String(length=100), nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("created_by_type", sa.String(length=32), nullable=False),
        sa.Column("created_by_id", sa.String(length=255), nullable=False),
        sa.Column("last_actor_type", sa.String(length=32), nullable=True),
        sa.Column("last_actor_id", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name="agent_session_group_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", "runtime_role", "id", name="agent_session_group_scope_id_unique"),
        sa.UniqueConstraint(
            "tenant_id", "app_id", "runtime_role", "normalized_name", name="agent_session_group_scope_name_unique"
        ),
    )
    op.create_index(
        "agent_session_group_scope_created_idx",
        "agent_session_groups",
        ["tenant_id", "app_id", "runtime_role", "created_at", "id"],
        unique=False,
    )


def downgrade():
    op.drop_index("agent_session_group_scope_created_idx", table_name="agent_session_groups")
    op.drop_table("agent_session_groups")
    op.drop_index("agent_session_scope_lifecycle_title_idx", table_name="agent_sessions")
    op.drop_index("agent_session_scope_lifecycle_group_activity_idx", table_name="agent_sessions")
    op.drop_index("agent_session_scope_lifecycle_activity_idx", table_name="agent_sessions")
    op.drop_table("agent_sessions")

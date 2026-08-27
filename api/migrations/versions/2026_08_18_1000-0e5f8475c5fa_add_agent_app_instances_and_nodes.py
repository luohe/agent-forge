"""add agent_app_instances and nodes

Revision ID: 0e5f8475c5fa
Revises: 6f5a9c2d8e1b
Create Date: 2026-08-18 10:00:00.000000

App container runtime metadata tables (Claude Agent SDK Client migration).
PostgreSQL stores only low-frequency binding/status metadata; heartbeat,
resource watermarks, runtime url, last_active_at, and storage bytes live in
Redis and are deliberately absent here. Session bodies live on node local disk.
"""

import sqlalchemy as sa
from alembic import op

import models
from models.agent_app_instance import AppInstanceStatus, NodeStatus

# revision identifiers, used by Alembic.
revision = "0e5f8475c5fa"
down_revision = "6f5a9c2d8e1b"
branch_labels = None
depends_on = None


def _is_pg(conn):
    return conn.dialect.name == "postgresql"


def upgrade():
    conn = op.get_bind()

    if _is_pg(conn):
        op.create_table(
            "nodes",
            sa.Column("node_id", sa.String(length=255), nullable=False),
            sa.Column("internal_url", sa.String(length=255), nullable=True),
            sa.Column("status", models.types.EnumText(NodeStatus, length=32), server_default="offline", nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("node_id", name="node_pkey"),
        )
        op.create_table(
            "agent_app_instances",
            sa.Column("id", models.types.StringUUID(), nullable=False),
            sa.Column("app_id", models.types.StringUUID(), nullable=False),
            sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
            sa.Column("node_id", sa.String(length=255), nullable=False),
            sa.Column(
                "status",
                models.types.EnumText(AppInstanceStatus, length=32),
                server_default="initializing",
                nullable=False,
            ),
            sa.Column("generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column("container_id", sa.String(length=255), nullable=True),
            sa.Column("local_data_path", sa.String(length=255), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.PrimaryKeyConstraint("id", name="agent_app_instance_pkey"),
            sa.UniqueConstraint("app_id", name="agent_app_instance_app_id_unique"),
        )
    else:
        op.create_table(
            "nodes",
            sa.Column("node_id", sa.String(length=255), nullable=False),
            sa.Column("internal_url", sa.String(length=255), nullable=True),
            sa.Column("status", models.types.EnumText(NodeStatus, length=32), server_default="offline", nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.PrimaryKeyConstraint("node_id", name="node_pkey"),
        )
        op.create_table(
            "agent_app_instances",
            sa.Column("id", models.types.StringUUID(), nullable=False),
            sa.Column("app_id", models.types.StringUUID(), nullable=False),
            sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
            sa.Column("node_id", sa.String(length=255), nullable=False),
            sa.Column(
                "status",
                models.types.EnumText(AppInstanceStatus, length=32),
                server_default="initializing",
                nullable=False,
            ),
            sa.Column("generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column("container_id", sa.String(length=255), nullable=True),
            sa.Column("local_data_path", sa.String(length=255), nullable=False),
            sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
            sa.PrimaryKeyConstraint("id", name="agent_app_instance_pkey"),
            sa.UniqueConstraint("app_id", name="agent_app_instance_app_id_unique"),
        )

    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.create_index("agent_app_instance_tenant_node_idx", ["tenant_id", "node_id"], unique=False)
        batch_op.create_index("agent_app_instance_status_idx", ["status"], unique=False)


def downgrade():
    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.drop_index("agent_app_instance_status_idx")
        batch_op.drop_index("agent_app_instance_tenant_node_idx")

    op.drop_table("agent_app_instances")
    op.drop_table("nodes")

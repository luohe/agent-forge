"""drop workflow_plugin_triggers and add prompt column to app_triggers

Plugin triggers are now carried on ``AppTrigger`` (subscription bound per agent,
one row per binding); the old workflow-node relationship table is obsolete. The
editable prompt template lives on ``AppTrigger.prompt`` (one per agent binding),
mirroring how schedule/webhook carry their ``prompt`` on their own source rows.

Revision ID: c3f8a11b7d2e
Revises: 5374180e1db2
Create Date: 2026-10-05

"""

import sqlalchemy as sa
from alembic import op

import models.types

# revision identifiers, used by Alembic.
revision = "c3f8a11b7d2e"
down_revision = "5374180e1db2"
branch_labels = None
depends_on = None


def upgrade():
    # Drop the obsolete workflow-node relationship table. No backfill: the rows
    # only linked plugin subscriptions to workflow nodes, which the Agent runtime
    # no longer has. Relationship moved to AppTrigger.source_id (existing column).
    op.drop_table("workflow_plugin_triggers")

    # Editable prompt template, one per agent binding (plugin trigger source).
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("prompt", sa.Text(), nullable=True, comment="Editable prompt template for plugin triggers")
        )


def downgrade():
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.drop_column("prompt")

    # Recreate the dropped table (schema mirrors the removed model).
    op.create_table(
        "workflow_plugin_triggers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("provider_id", sa.String(length=512), nullable=False),
        sa.Column("event_name", sa.String(length=255), nullable=False),
        sa.Column("subscription_id", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("current_timestamp")),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("current_timestamp"),
        ),
        sa.PrimaryKeyConstraint("id", name="workflow_plugin_trigger_pkey"),
        sa.Index("workflow_plugin_trigger_tenant_subscription_idx", "tenant_id", "subscription_id", "event_name"),
        sa.UniqueConstraint("app_id", "node_id", name="uniq_app_node_subscription"),
    )
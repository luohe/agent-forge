"""drop node_id, add source_id from app_triggers

Revision ID: 6b0bb9333db6
Revises: 5c2d8f1a4b6e
Create Date: 2026-10-04 13:30:00.000000

"""

import sqlalchemy as sa
from alembic import op

import models.types

# revision identifiers, used by Alembic.
revision = "6b0bb9333db6"
down_revision = "5c2d8f1a4b6e"
branch_labels = None
depends_on = None


def upgrade():
    # app_triggers.node_id was the workflow-graph node key backing trigger status
    # mapping. AgentForge has no workflow graph, so it is replaced by source_id:
    # the owning source row id (WorkflowSchedulePlan / WorkflowWebhookTrigger /
    # WorkflowPluginTrigger). Mirrors the schedule/webhook drop in 5c2d8f1a4b6e and
    # keeps one AppTrigger row per source for independent enable/disable.
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.drop_column("node_id")
        batch_op.add_column(sa.Column("source_id", models.types.StringUUID(), nullable=True))
        batch_op.create_index("app_trigger_source_idx", ["source_id"])


def downgrade():
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.drop_index("app_trigger_source_idx")
        batch_op.drop_column("source_id")
        batch_op.add_column(sa.Column("node_id", sa.String(length=64), nullable=True))
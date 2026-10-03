"""drop node_id from schedule and webhook trigger tables

Revision ID: 5c2d8f1a4b6e
Revises: 9994c5160b46
Create Date: 2026-10-04 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "5c2d8f1a4b6e"
down_revision = "9994c5160b46"
branch_labels = None
depends_on = None


def upgrade():
    # workflow_schedule_plans: node_id was the workflow-graph node key backing the
    # uniq_app_node constraint. AgentForge has no workflow graph; the trigger source
    # keys schedules by app_id only.
    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.drop_constraint("uniq_app_node", type_="unique")
        batch_op.drop_column("node_id")

    # workflow_webhook_triggers: node_id backed uniq_node for the same reason.
    # webhook records are now provisioned by webhook_id/app_id.
    with op.batch_alter_table("workflow_webhook_triggers", schema=None) as batch_op:
        batch_op.drop_constraint("uniq_node", type_="unique")
        batch_op.drop_column("node_id")


def downgrade():
    with op.batch_alter_table("workflow_webhook_triggers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("node_id", sa.String(length=64), nullable=False, server_default=sa.text("''"))
        )
        batch_op.create_unique_constraint("uniq_node", ["app_id", "node_id"])

    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("node_id", sa.String(length=64), nullable=False, server_default=sa.text("''"))
        )
        batch_op.create_unique_constraint("uniq_app_node", ["app_id", "node_id"])
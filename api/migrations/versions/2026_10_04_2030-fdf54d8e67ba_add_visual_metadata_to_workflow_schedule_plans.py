"""add visual-mode metadata columns to workflow_schedule_plans

Revision ID: fdf54d8e67ba
Revises: 6b0bb9333db6
Create Date: 2026-10-04 20:30:00.000000

"""

import sqlalchemy as sa
from alembic import op

import models.types

# revision identifiers, used by Alembic.
revision = "fdf54d8e67ba"
down_revision = "6b0bb9333db6"
branch_labels = None
depends_on = None


def upgrade():
    # Store the visual authoring surface (mode/frequency/visual_config) as first-class
    # columns so an existing schedule can be edited back into the visual form, rather
    # than relying on a lossy reverse-derivation from cron_expression. Mirrors how Dify
    # carried these fields on the trigger-schedule node's payload.
    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("mode", sa.String(length=16), nullable=False, server_default="cron")
        )
        batch_op.add_column(
            sa.Column("frequency", sa.String(length=16), nullable=True, default=None)
        )
        batch_op.add_column(
            sa.Column("visual_config", sa.JSON(), nullable=True, default=None)
        )


def downgrade():
    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.drop_column("visual_config")
        batch_op.drop_column("frequency")
        batch_op.drop_column("mode")
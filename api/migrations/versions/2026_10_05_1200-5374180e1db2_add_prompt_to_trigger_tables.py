"""add prompt columns to schedule plans and webhook triggers

Revision ID: 5374180e1db2
Revises: fdf54d8e67ba
Create Date: 2026-10-05 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "5374180e1db2"
down_revision = "fdf54d8e67ba"
branch_labels = None
depends_on = None

DEFAULT_PROMPT = "请处理本次触发内容。"


def upgrade():
    # Each trigger source now carries a user-authored prompt that is fed to the Agent.
    # Prompt is mandatory on creation (validated at the control/editor boundary), but the
    # column is additive with an empty server default so existing rows can be backfilled.
    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("prompt", sa.String(length=4096), nullable=False, server_default="")
        )
    with op.batch_alter_table("workflow_webhook_triggers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("prompt", sa.String(length=4096), nullable=False, server_default="")
        )

    # Backfill the pre-existing rows (test-era rows added before prompt existed) with a
    # neutral default so the mandatory-prompt reads never observe an empty instruction.
    op.execute(
        sa.text("UPDATE workflow_schedule_plans SET prompt = :prompt WHERE prompt = ''").bindparams(
            prompt=DEFAULT_PROMPT
        )
    )
    op.execute(
        sa.text("UPDATE workflow_webhook_triggers SET prompt = :prompt WHERE prompt = ''").bindparams(
            prompt=DEFAULT_PROMPT
        )
    )


def downgrade():
    with op.batch_alter_table("workflow_webhook_triggers", schema=None) as batch_op:
        batch_op.drop_column("prompt")
    with op.batch_alter_table("workflow_schedule_plans", schema=None) as batch_op:
        batch_op.drop_column("prompt")
"""add agent session/run to workflow trigger logs

Revision ID: 9994c5160b46
Revises: 4a8d1f6c2b73
Create Date: 2026-10-03 12:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

from models.types import StringUUID

# revision identifiers, used by Alembic.
revision = "9994c5160b46"
down_revision = "4a8d1f6c2b73"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("workflow_trigger_logs", schema=None) as batch_op:
        batch_op.add_column(sa.Column("session_id", StringUUID(), nullable=True))
        batch_op.add_column(sa.Column("run_id", StringUUID(), nullable=True))


def downgrade():
    with op.batch_alter_table("workflow_trigger_logs", schema=None) as batch_op:
        batch_op.drop_column("run_id")
        batch_op.drop_column("session_id")
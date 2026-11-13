"""add agent_app_instances.fault_code

Revision ID: d5e6f7a8b9c0
Revises: b2c3d4e5f6a7
Create Date: 2026-11-13 10:00:00.000000

Schema:
- ``agent_app_instances`` gains a nullable ``fault_code`` (String(64)) recording a
  terminal lifecycle fault observed from the node (a rejected lifecycle body or
  runtime env). A non-null value marks the row permanently unserviceable until an
  explicit user action re-arms one attempt; retrying on its own cannot succeed.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d5e6f7a8b9c0"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.add_column(sa.Column("fault_code", sa.String(length=64), nullable=True))


def downgrade():
    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.drop_column("fault_code")

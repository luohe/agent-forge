"""agent node config_dirty flag (self-config push, A 方案下发)

Revision ID: b4d2e6f8a9c1
Revises: a3c5e7f9b1d2
Create Date: 2026-11-19 10:00:00.000000

``nodes.config_dirty`` marks "this node has unsynced self-config changes".
Console pushes the full self-config on every change (offline/online/bind/unbind/
global config) and clears the flag on the node's ack / register; a lightweight
retry driver only re-pushes dirty rows. Replaces the node's periodic config-pull.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "b4d2e6f8a9c1"
down_revision = "a3c5e7f9b1d2"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("config_dirty", sa.Boolean(), nullable=False, server_default=sa.text("0")))


def downgrade():
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.drop_column("config_dirty")

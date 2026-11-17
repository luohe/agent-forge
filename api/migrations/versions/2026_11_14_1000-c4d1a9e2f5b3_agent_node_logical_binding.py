"""agent node logical binding: physical attachment + service/deployment switches

Revision ID: c4d1a9e2f5b3
Revises: 7a2c9e1f4d5b
Create Date: 2026-11-14 10:00:00.000000

Schema:
- ``nodes`` gains four columns decoupling the logical node (business config,
  control-plane-owned) from the physical node (resource-only):
  ``physical_node_id`` (NULL = unbound; UNIQUE index enforces one physical -> one
  logical, i.e. the 1:1 binding),
  ``service_state`` (serving/offline admin switch),
  ``deployment_enabled`` (admin placement switch, default true),
  ``last_seen`` (last register/bind time, observability only — heartbeat liveness
  stays in Redis and is never written here).

Data:
- Existing node rows get ``physical_node_id=NULL`` / ``service_state='serving'`` /
  ``deployment_enabled=true`` / ``last_seen=NULL``, preserving today's "online =
  serving and placeable" behavior. No binding backfill: shipped lock-step, no
  legacy-compat (no-legacy-compat-prelaunch).
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "c4d1a9e2f5b3"
down_revision = "7a2c9e1f4d5b"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("physical_node_id", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column("service_state", sa.String(length=32), nullable=False, server_default=sa.text("'serving'"))
        )
        batch_op.add_column(sa.Column("deployment_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1")))
        batch_op.add_column(sa.Column("last_seen", sa.DateTime(), nullable=True))

    # UNIQUE on a nullable column allows many NULLs (many unbound logical nodes)
    # but only one bound physical per logical — the DB-level half of the 1:1 rule.
    op.create_index("uq_nodes_physical_node_id", "nodes", ["physical_node_id"], unique=True)


def downgrade():
    op.drop_index("uq_nodes_physical_node_id", table_name="nodes")
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.drop_column("last_seen")
        batch_op.drop_column("deployment_enabled")
        batch_op.drop_column("service_state")
        batch_op.drop_column("physical_node_id")

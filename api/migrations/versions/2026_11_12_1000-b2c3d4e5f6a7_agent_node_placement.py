"""agent node placement: node placement columns + app-level node binding

Revision ID: b2c3d4e5f6a7
Revises: 20261110modelcfg
Create Date: 2026-11-12 10:00:00.000000

Schema:
- ``nodes`` gains the placement declaration reported at registration:
  ``allowed_tenants`` (comma-separated tenant ids, '' = all tenants),
  ``max_apps`` (NULL = unlimited), ``display_name`` (NULL falls back to node_id).
- New ``agent_app_node_bindings`` table: one app-level binding row per Agent App
  (app_id primary key), created in the app-creation transaction and read by the
  async provisioning path so preview and published land on the same node.

Data:
- Existing node rows get the defaults (all tenants / unlimited / no display
  name), which preserves today's behavior.
- Existing Agent Apps are backfilled from ``agent_app_instances``: the preview
  row wins (ADR-3 decision 2); apps without any instance row stay unbound and
  fall back to the legacy scheduler on first run, then write the binding back.
  The backfill is idempotent (app_id primary key dedupes reruns).
"""

import sqlalchemy as sa
from alembic import op

import models
from libs.datetime_utils import naive_utc_now

# revision identifiers, used by Alembic.
revision = "b2c3d4e5f6a7"
down_revision = "20261110modelcfg"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("allowed_tenants", sa.String(length=1024), nullable=False, server_default=sa.text("''"))
        )
        batch_op.add_column(sa.Column("max_apps", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("display_name", sa.String(length=255), nullable=True))

    op.create_table(
        "agent_app_node_bindings",
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("node_id", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.PrimaryKeyConstraint("app_id", name="agent_app_node_binding_pkey"),
        sa.Index("agent_app_node_binding_node_idx", "node_id"),
        sa.Index("agent_app_node_binding_tenant_idx", "tenant_id"),
    )

    # Backfill bindings from existing instances: preview row wins (ADR-3 decision 2).
    # The NOT EXISTS anti-join keeps the migration idempotent and portable across
    # MySQL/PostgreSQL/SQLite (ON CONFLICT is Postgres/SQLite-only); the app_id
    # primary key dedupes preview-vs-published disagreement. Apps whose preview/
    # published rows disagree resolve to the preview node's binding while the
    # published instance row keeps its own node_id (documented, no split data
    # exists today).
    op.execute(
        sa.text(
            "INSERT INTO agent_app_node_bindings (app_id, tenant_id, node_id, created_at) "
            "SELECT i.app_id, i.tenant_id, i.node_id, :now FROM agent_app_instances i "
            "WHERE i.runtime_role = 'preview' "
            "AND NOT EXISTS (SELECT 1 FROM agent_app_node_bindings b WHERE b.app_id = i.app_id)"
        ).bindparams(now=naive_utc_now())
    )
    op.execute(
        sa.text(
            "INSERT INTO agent_app_node_bindings (app_id, tenant_id, node_id, created_at) "
            "SELECT i.app_id, i.tenant_id, i.node_id, :now FROM agent_app_instances i "
            "WHERE i.runtime_role = 'published' "
            "AND NOT EXISTS (SELECT 1 FROM agent_app_node_bindings b WHERE b.app_id = i.app_id)"
        ).bindparams(now=naive_utc_now())
    )


def downgrade():
    op.drop_table("agent_app_node_bindings")
    with op.batch_alter_table("nodes", schema=None) as batch_op:
        batch_op.drop_column("display_name")
        batch_op.drop_column("max_apps")
        batch_op.drop_column("allowed_tenants")

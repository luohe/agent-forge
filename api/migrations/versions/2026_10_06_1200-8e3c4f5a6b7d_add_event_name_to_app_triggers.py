"""add event_name column to app_triggers

Plugin trigger bindings may optionally scope to a single event of the
subscription. ``event_name`` is nullable: ``NULL`` keeps the existing
"listen to every event of the subscription" semantics, while a non-NULL value
narrows the binding to exactly one named event. No backfill: existing rows
stay ``NULL`` and therefore keep their full-event behavior, so the migration
is backward compatible.

Revision ID: 8e3c4f5a6b7d
Revises: c3f8a11b7d2e
Create Date: 2026-10-06

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "8e3c4f5a6b7d"
down_revision = "c3f8a11b7d2e"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "event_name",
                sa.String(length=255),
                nullable=True,
                comment="Optional plugin event name; NULL listens to every event of the subscription",
            )
        )


def downgrade():
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.drop_column("event_name")
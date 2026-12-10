"""add skill package versions and agent skill bindings

Revision ID: d8e9f0a1b2c3
Revises: c7e1a4b92d10
Create Date: 2026-12-10 16:00:00.000000

``skill_package_versions``：租户级 ZIP 包库（sha256 幂等）。
``skill_bindings``：按 Agent 的绑定关系（与包库解耦）。
"""

import sqlalchemy as sa
from alembic import op

import models.types

revision = "d8e9f0a1b2c3"
down_revision = "c7e1a4b92d10"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "skill_package_versions",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_ref", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("source_version", sa.String(length=64), nullable=True),
        # MySQL rejects DEFAULT on TEXT (error 1101). The ORM writes "" itself.
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("skill_md_excerpt", sa.Text(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("imported_by", models.types.StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.PrimaryKeyConstraint("id", name="skill_package_versions_pkey"),
        sa.UniqueConstraint("tenant_id", "sha256", name="uq_skill_package_versions_tenant_sha256"),
    )
    op.create_index(
        "idx_skill_package_versions_source",
        "skill_package_versions",
        ["tenant_id", "source_type", "source_ref", "source_version"],
    )

    op.create_table(
        "skill_bindings",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("agent_id", models.types.StringUUID(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("source_ref", sa.String(length=255), nullable=False),
        sa.Column("remote_versions", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'bound'")),
        sa.Column("bound_by", models.types.StringUUID(), nullable=True),
        sa.Column("bound_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.PrimaryKeyConstraint("id", name="skill_bindings_pkey"),
        sa.UniqueConstraint(
            "tenant_id",
            "agent_id",
            "source_type",
            "source_ref",
            name="uq_skill_bindings_agent_source",
        ),
    )
    op.create_index("idx_skill_bindings_agent", "skill_bindings", ["tenant_id", "agent_id"])


def downgrade():
    op.drop_index("idx_skill_bindings_agent", table_name="skill_bindings")
    op.drop_table("skill_bindings")
    op.drop_index("idx_skill_package_versions_source", table_name="skill_package_versions")
    op.drop_table("skill_package_versions")

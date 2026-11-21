"""add plugin catalog entries table

Revision ID: ab39a71e39aa
Revises: b4d2e6f8a9c1
Create Date: 2026-11-21 10:00:00.000000

``plugin_catalog_entries`` 是全站一份的插件目录表（只收 tool/trigger）。
包体 / icon / README 字节走 api/extensions/storage，DB 只存 key。
"""

import sqlalchemy as sa
from alembic import op

import models.types

# revision identifiers, used by Alembic.
revision = "ab39a71e39aa"
down_revision = "b4d2e6f8a9c1"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "plugin_catalog_entries",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("org", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=16), nullable=False),
        sa.Column("label", sa.JSON(), nullable=False),
        sa.Column("description", sa.JSON(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("memory", sa.BigInteger(), nullable=False),
        sa.Column("permissions", sa.JSON(), nullable=False),
        sa.Column("domains", sa.JSON(), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("pkg_key", sa.String(length=255), nullable=False),
        sa.Column("icon_key", sa.String(length=255), nullable=True),
        sa.Column("readme_key", sa.String(length=255), nullable=True),
        sa.Column("uploader_id", models.types.StringUUID(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default=sa.text("'listed'")),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.PrimaryKeyConstraint("id", name="plugin_catalog_entries_pkey"),
        sa.UniqueConstraint("org", "name", name="uq_plugin_catalog_org_name"),
    )
    op.create_index("idx_plugin_catalog_category_status", "plugin_catalog_entries", ["category", "status"])
    op.create_index("idx_plugin_catalog_uploader", "plugin_catalog_entries", ["uploader_id"])


def downgrade():
    op.drop_table("plugin_catalog_entries")

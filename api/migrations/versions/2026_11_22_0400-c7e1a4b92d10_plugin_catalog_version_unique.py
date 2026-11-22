"""plugin catalog versions are unique per org/name/version

Revision ID: c7e1a4b92d10
Revises: ab39a71e39aa
Create Date: 2026-11-22 04:00:00.000000

同一插件可以有多个版本。已发布的版本不能覆盖，所以唯一约束从 (org, name) 改为 (org, name, version)。
"""

from alembic import op

revision = "c7e1a4b92d10"
down_revision = "ab39a71e39aa"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_plugin_catalog_org_name", "plugin_catalog_entries", type_="unique")
    op.create_unique_constraint(
        "uq_plugin_catalog_org_name_version",
        "plugin_catalog_entries",
        ["org", "name", "version"],
    )


def downgrade():
    op.drop_constraint("uq_plugin_catalog_org_name_version", "plugin_catalog_entries", type_="unique")
    op.create_unique_constraint("uq_plugin_catalog_org_name", "plugin_catalog_entries", ["org", "name"])

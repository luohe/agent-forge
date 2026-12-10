"""skill package unique by source+sha256; reuse storage across sources

Revision ID: f3a4b5c6d7e8
Revises: e1f2a3b4c5d6
Create Date: 2026-12-10 17:30:00.000000

原 ``(tenant_id, sha256)`` 全局唯一会让跨 source（upload vs skillhub）同内容
无法各有一条元数据，导致 binding 的 synced_versions 空洞。
改为 ``(tenant_id, source_type, source_ref, sha256)``；同 hash 跨 source 复用 storage_key。
"""

from alembic import op

revision = "f3a4b5c6d7e8"
down_revision = "e1f2a3b4c5d6"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_skill_package_versions_tenant_sha256", "skill_package_versions", type_="unique")
    op.create_index(
        "idx_skill_package_versions_tenant_sha256",
        "skill_package_versions",
        ["tenant_id", "sha256"],
    )
    op.create_unique_constraint(
        "uq_skill_package_versions_tenant_source_sha256",
        "skill_package_versions",
        ["tenant_id", "source_type", "source_ref", "sha256"],
    )


def downgrade():
    op.drop_constraint("uq_skill_package_versions_tenant_source_sha256", "skill_package_versions", type_="unique")
    op.drop_index("idx_skill_package_versions_tenant_sha256", table_name="skill_package_versions")
    op.create_unique_constraint(
        "uq_skill_package_versions_tenant_sha256",
        "skill_package_versions",
        ["tenant_id", "sha256"],
    )

"""scope agent app instances by runtime role

Revision ID: 4a8d1f6c2b73
Revises: 0e5f8475c5fa
Create Date: 2026-09-08 12:00:00.000000

Existing instances remain Preview instances and retain their persisted local data
paths. Applied configuration identity starts unknown and is populated only after
a later successful role-aware provision.
"""

import sqlalchemy as sa
from alembic import op

import models

# revision identifiers, used by Alembic.
revision = "4a8d1f6c2b73"
down_revision = "0e5f8475c5fa"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.add_column(sa.Column("runtime_role", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("applied_config_source_kind", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("applied_config_source_id", models.types.StringUUID(), nullable=True))
        batch_op.add_column(sa.Column("applied_config_fingerprint", sa.String(length=64), nullable=True))

    op.execute(sa.text("UPDATE agent_app_instances SET runtime_role = 'preview' WHERE runtime_role IS NULL"))

    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.drop_constraint("agent_app_instance_app_id_unique", type_="unique")
        batch_op.create_unique_constraint(
            "agent_app_instance_app_role_unique",
            ["app_id", "runtime_role"],
        )
        batch_op.create_index(
            "agent_app_instance_tenant_app_role_status_idx",
            ["tenant_id", "app_id", "runtime_role", "status"],
            unique=False,
        )
        batch_op.alter_column(
            "runtime_role",
            existing_type=sa.String(length=32),
            nullable=False,
            server_default=sa.text("'preview'"),
        )


def downgrade():
    connection = op.get_bind()
    # 离线 SQL 生成(--sql)模式下 get_bind() 返回 Engine/None 而非 Connection,无真实行可读;
    # 只在线迁移(以及直接构造 Connection 的单测)才跑数据守卫。
    if isinstance(connection, sa.engine.Connection):
        duplicate_app_id = connection.execute(
            sa.text(
                "SELECT app_id FROM agent_app_instances "
                "GROUP BY app_id HAVING COUNT(*) > 1 LIMIT 1"
            )
        ).scalar_one_or_none()
        if duplicate_app_id is not None:
            raise RuntimeError(
                "cannot downgrade role-scoped agent app instances while an app has multiple runtime roles; "
                f"remove the extra instances for app_id={duplicate_app_id} first"
            )

    with op.batch_alter_table("agent_app_instances", schema=None) as batch_op:
        batch_op.drop_index("agent_app_instance_tenant_app_role_status_idx")
        batch_op.drop_constraint("agent_app_instance_app_role_unique", type_="unique")
        batch_op.create_unique_constraint("agent_app_instance_app_id_unique", ["app_id"])
        batch_op.drop_column("applied_config_fingerprint")
        batch_op.drop_column("applied_config_source_id")
        batch_op.drop_column("applied_config_source_kind")
        batch_op.drop_column("runtime_role")

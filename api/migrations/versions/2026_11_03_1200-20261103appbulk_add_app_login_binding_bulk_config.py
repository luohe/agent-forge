"""add app_login_binding_bulk_config (app-level bulk authorize config)

app-bulk-login-binding ADR 决策 6: 一键授权配置独立持久化到独立表。

- 主键 ``id`` + 唯一约束 ``UNIQUE(tenant_id, app_id)``(一个 App 至多一份配置);
  仅加 ``(tenant_id, app_id)`` 复合索引,不为 app_id 单建索引。
- **无 ForeignKey**:与兄弟表 ``offline_login_bindings`` 同风格,租户/App 边界由
  应用层维护;App 生命周期清理为未来独立小需求,不在本 migration 级联。
- ``policy × custom_days`` 一致性在应用层(Pydantic + service 防御),不下推 DB CHECK。
- ``enabled / enabled_remote`` 由 schema 默认值承担(TRUE / FALSE);一期无 UI 写入口。

Revision ID: 20261103appbulk
Revises: 20261031offlb
Create Date: 2026-11-03 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

from models.types import StringUUID

# revision identifiers, used by Alembic.
revision = "20261103appbulk"
down_revision = "20261031offlb"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_login_binding_bulk_config",
        sa.Column("id", StringUUID(), nullable=False),
        sa.Column("tenant_id", StringUUID(), nullable=False),
        sa.Column("app_id", StringUUID(), nullable=False),
        sa.Column(
            "default_expires_policy",
            sa.String(length=16),
            nullable=False,
            comment="follow_cookie | custom_days(取值约束在应用层)",
        ),
        sa.Column("custom_days", sa.Integer(), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("enabled_remote", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("updated_by", StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="app_login_binding_bulk_config_pkey"),
        sa.UniqueConstraint("tenant_id", "app_id", name="uq_app_login_binding_bulk_config"),
    )
    op.create_index(
        "idx_app_login_binding_bulk_config_app",
        "app_login_binding_bulk_config",
        ["tenant_id", "app_id"],
    )


def downgrade():
    # 新表零存量;更新 routine 走应用层,直接 DROP 无数据丢失风险。
    op.drop_index("idx_app_login_binding_bulk_config_app", table_name="app_login_binding_bulk_config")
    op.drop_table("app_login_binding_bulk_config")

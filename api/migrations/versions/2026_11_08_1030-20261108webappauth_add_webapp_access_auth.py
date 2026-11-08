"""add webapp access auth (access_mode + enable_sso + member whitelist)

WebApp 访问鉴权本地化(路径甲,无企业插件):

- ``sites.access_mode`` ∈ {public, private, private_all, sso_verified},默认 public
  保证存量已发布 Agent 行为不变(当前全匿名)。
- ``sites.enable_sso`` 布尔,SSO 能力开关,默认 false。
- ``webapp_access_controls`` 指定成员白名单(决策 4),本地无群组概念,
  subject 恒为 account 级。

Revision ID: 20261108webappauth
Revises: 20261108pubat
Create Date: 2026-11-08 10:30:00.000000

"""

import sqlalchemy as sa
from alembic import op

import models

# revision identifiers, used by Alembic.
revision = "20261108webappauth"
down_revision = "20261108pubat"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("sites", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("access_mode", sa.String(length=16), server_default=sa.text("'public'"), nullable=False)
        )
        batch_op.add_column(sa.Column("enable_sso", sa.Boolean(), server_default=sa.text("false"), nullable=False))

    op.create_table(
        "webapp_access_controls",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("app_id", models.types.StringUUID(), nullable=False),
        sa.Column("account_id", models.types.StringUUID(), nullable=False),
        sa.Column("created_by", models.types.StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="webapp_access_control_pkey"),
        sa.UniqueConstraint("app_id", "account_id", name="webapp_access_control_app_account_uniq"),
    )
    with op.batch_alter_table("webapp_access_controls", schema=None) as batch_op:
        batch_op.create_index("webapp_access_control_app_id_idx", ["app_id"], unique=False)


def downgrade():
    with op.batch_alter_table("webapp_access_controls", schema=None) as batch_op:
        batch_op.drop_index("webapp_access_control_app_id_idx")
    op.drop_table("webapp_access_controls")

    with op.batch_alter_table("sites", schema=None) as batch_op:
        batch_op.drop_column("enable_sso")
        batch_op.drop_column("access_mode")

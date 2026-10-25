"""add trigger_login_bindings table

新增「触发器登录态绑定」长期表(后端 TRD §1 / 决策 1)。

- ``UNIQUE(tenant_id, trigger_id, registered_domain)``:同一 (trigger, domain) 一行 binding。
- 唯一敏感列 ``wrapped_capture`` 为 AES-256-GCM base64;其他字段业务必须明文。
- 状态机单向 ``active → revoked / expired``,第一期不新增 ``notified_offsets`` 列。

Revision ID: 20261025trlgb
Revises: b7d1e4a9c2f6
Create Date: 2026-10-25 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

from models.types import StringUUID

# revision identifiers, used by Alembic.
revision = "20261025trlgb"
down_revision = "b7d1e4a9c2f6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "trigger_login_bindings",
        sa.Column("id", StringUUID(), nullable=False),
        sa.Column("tenant_id", StringUUID(), nullable=False),
        sa.Column("app_id", StringUUID(), nullable=False),
        sa.Column("trigger_id", StringUUID(), nullable=False),
        sa.Column("account_id", StringUUID(), nullable=False),
        sa.Column("registered_domain", sa.String(length=255), nullable=False),
        sa.Column("capture_source", sa.String(length=20), nullable=False),
        sa.Column("wrapped_capture", sa.Text(), nullable=False),
        sa.Column("tenant_capture_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("item_expires_at", sa.BigInteger(), nullable=False),
        sa.Column("user_expires_policy", sa.String(length=20), nullable=False, server_default="follow_cookie"),
        sa.Column("custom_days", sa.Integer(), nullable=True),
        sa.Column("effective_expires_at", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="active"),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_by", StringUUID(), nullable=True),
        sa.Column("revoked_reason", sa.String(length=32), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.PrimaryKeyConstraint("id", name="trigger_login_bindings_pkey"),
        sa.UniqueConstraint(
            "tenant_id", "trigger_id", "registered_domain", name="unique_trigger_login_binding"
        ),
    )
    op.create_index(
        "idx_trigger_login_binding_tenant_trigger",
        "trigger_login_bindings",
        ["tenant_id", "trigger_id"],
    )
    op.create_index(
        "idx_trigger_login_binding_account",
        "trigger_login_bindings",
        ["account_id"],
    )
    op.create_index(
        "idx_trigger_login_binding_status_expires",
        "trigger_login_bindings",
        ["status", "effective_expires_at"],
    )
    op.create_index(
        "idx_trigger_login_binding_registered_domain",
        "trigger_login_bindings",
        ["registered_domain"],
    )


def downgrade():
    op.drop_index("idx_trigger_login_binding_registered_domain", table_name="trigger_login_bindings")
    op.drop_index("idx_trigger_login_binding_status_expires", table_name="trigger_login_bindings")
    op.drop_index("idx_trigger_login_binding_account", table_name="trigger_login_bindings")
    op.drop_index("idx_trigger_login_binding_tenant_trigger", table_name="trigger_login_bindings")
    op.drop_table("trigger_login_bindings")

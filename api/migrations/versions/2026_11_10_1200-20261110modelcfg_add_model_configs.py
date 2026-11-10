"""add model_configs (独立模型配置库)

agent-model-config ADR-1：单表自包含配置条目（name 租户内唯一 + litellm
provider/model/api_base + encrypted_config(RSA) + default_model_parameters
+ model_info），覆盖 6 类 ModelType。旧 provider_* 表不动（ADR-2 双轨过渡）。

Revision ID: 20261110modelcfg
Revises: 20261108webappauth
Create Date: 2026-11-10 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

import models

# revision identifiers, used by Alembic.
revision = "20261110modelcfg"
down_revision = "20261108webappauth"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "model_configs",
        sa.Column("id", models.types.StringUUID(), nullable=False),
        sa.Column("tenant_id", models.types.StringUUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("model_type", sa.String(length=40), nullable=False),
        sa.Column("litellm_provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=255), nullable=False),
        sa.Column("api_base", sa.String(length=1024), nullable=True),
        sa.Column("encrypted_config", models.types.LongText(), nullable=False),
        sa.Column("default_model_parameters", models.types.AdjustedJSON(), nullable=True),
        sa.Column("model_info", models.types.AdjustedJSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_by", models.types.StringUUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="model_config_pkey"),
        sa.UniqueConstraint("tenant_id", "name", name="model_config_tenant_name_uniq"),
    )
    with op.batch_alter_table("model_configs", schema=None) as batch_op:
        batch_op.create_index("model_config_tenant_type_idx", ["tenant_id", "model_type"], unique=False)
        batch_op.create_index("model_config_tenant_type_model_idx", ["tenant_id", "model_type", "model"], unique=False)


def downgrade():
    with op.batch_alter_table("model_configs", schema=None) as batch_op:
        batch_op.drop_index("model_config_tenant_type_model_idx")
        batch_op.drop_index("model_config_tenant_type_idx")
    op.drop_table("model_configs")

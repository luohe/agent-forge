"""api_tokens: support olb- key type (app-remote-login-binding v3)

app-remote-login-binding ADR 决策 1 + 决策 11:

- ``type`` 列宽 ``VARCHAR(16)`` → ``VARCHAR(32)``:新枚举值 ``'offline_login_binding'``(21 字符)
  超出现有列宽,Postgres 会拒绝 INSERT。
- ``created_by UUID NULL``:olb- key 颁发者 Account.id,远程端点反查作 ``bulk_authorize``
  的 ``account`` 参数(决策 11);历史行 / 旧类型保持 NULL。
- ``name VARCHAR(255) NULL``:olb- key 的人工标识(上限 2 把时区分用途,决策 10);
  旧 ``app-`` / ``ds-`` key 行保持 NULL。

Revision ID: 20261105olbkey
Revises: 20261103appbulk
Create Date: 2026-11-04 15:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

from models.types import StringUUID

# revision identifiers, used by Alembic.
revision = "20261105olbkey"
down_revision = "20261103appbulk"
branch_labels = None
depends_on = None


def upgrade():
    # 列宽扩充必须先于新枚举值 INSERT — 同 varchar 类型,Postgres 直接重写元数据。
    op.alter_column(
        "api_tokens",
        "type",
        type_=sa.String(32),
        existing_type=sa.String(16),
        existing_nullable=False,
    )
    op.add_column("api_tokens", sa.Column("created_by", StringUUID(), nullable=True))
    op.add_column("api_tokens", sa.Column("name", sa.String(length=255), nullable=True))


def downgrade():
    # 回滚列宽前需先把 'offline_login_binding' 行清掉,否则 UPDATE 写回 VARCHAR(16) 报错。
    op.execute("DELETE FROM api_tokens WHERE type = 'offline_login_binding'")
    op.drop_column("api_tokens", "name")
    op.drop_column("api_tokens", "created_by")
    op.alter_column(
        "api_tokens",
        "type",
        type_=sa.String(16),
        existing_type=sa.String(32),
        existing_nullable=False,
    )

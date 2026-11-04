"""app_login_binding_bulk_config: add selections JSON column (app-remote-login-binding v3)

app-remote-login-binding ADR 决策 7:

- ``selections sa.JSON NULL``:行级选择完整 blob,形状::

    {"version": 1, "items": [{scope_type, scope_id, tool_id, registered_domain,
                               declaration_type, selected,
                               user_expires_policy|None, custom_days|None}, ...]}

- ``selections=NULL`` 表示 console ⚙ 弹窗**从未保存过**;Service API 远程端点对此返回
  404 ``bulk_selection_not_found``(决策 9)。
- 不新建独立选择表:真实查询模式永远是"按 App 一次读全部",单一 blob 足够(决策 7);
  v2 已有 ``default_expires_policy / custom_days / enabled`` 冻结列保持 frozen 不动。

Revision ID: 20261105olbsel
Revises: 20261105olbkey
Create Date: 2026-11-04 15:01:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261105olbsel"
down_revision = "20261105olbkey"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "app_login_binding_bulk_config",
        sa.Column("selections", sa.JSON(), nullable=True),
    )


def downgrade():
    op.drop_column("app_login_binding_bulk_config", "selections")

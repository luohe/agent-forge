"""unify trigger_login_bindings into offline_login_bindings (scope discriminator)

service-api-login-binding ADR 决策 2: 脱机登录态统一表。

- ``trigger_login_bindings`` → ``offline_login_bindings``,加 ``scope_type`` +
  ``scope_id`` 判别列;既有行 backfill 为 ``scope_type='trigger', scope_id=trigger_id``。
- 唯一约束重建为 ``UNIQUE(tenant_id, scope_type, scope_id, registered_domain)``。
- **零重加密**:不动 ``wrapped_capture`` / ``tenant_capture_version`` / 任何行内容;
  KEK 盐第二段由 trigger_id 泛化为 scope_id,既有行 scope_id == 原 trigger_id,
  盐逐字节不变(迁移正确性单测锁定)。
- 部署语义(后端 TRD §2):停机窗口内原子切换,不建设双读兼容层同一发布内完成。

Revision ID: 20261031offlb
Revises: a7f3c1d95e82
Create Date: 2026-10-31 12:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

from models.types import StringUUID

# revision identifiers, used by Alembic.
revision = "20261031offlb"
down_revision = "a7f3c1d95e82"
branch_labels = None
depends_on = None


def upgrade():
    # 1) 表改名(表级对象:索引随表走,约束名不随迁)
    op.rename_table("trigger_login_bindings", "offline_login_bindings")
    op.execute(
        "ALTER TABLE offline_login_bindings RENAME CONSTRAINT trigger_login_bindings_pkey "
        "TO offline_login_bindings_pkey"
    )

    # 2) 加 scope 判别列(先可空,backfill 后再收紧)
    op.add_column("offline_login_bindings", sa.Column("scope_type", sa.String(length=16), nullable=True))
    op.add_column("offline_login_bindings", sa.Column("scope_id", StringUUID(), nullable=True))

    # 3) backfill:既有行语义 = trigger 入口,scope_id = 原 trigger_id(盐逐字节不变)
    op.execute("UPDATE offline_login_bindings SET scope_type = 'trigger', scope_id = trigger_id")

    # 4) NOT NULL 收紧
    op.alter_column("offline_login_bindings", "scope_type", nullable=False)
    op.alter_column("offline_login_bindings", "scope_id", nullable=False)

    # 5) 唯一约束重建(先删依赖旧列的约束)
    op.drop_constraint("unique_trigger_login_binding", "offline_login_bindings", type_="unique")
    op.create_unique_constraint(
        "unique_offline_login_binding",
        "offline_login_bindings",
        ["tenant_id", "scope_type", "scope_id", "registered_domain"],
    )

    # 6) 索引:先删依赖 trigger_id 的复合索引再建新索引;其余索引仅改名
    op.drop_index("idx_trigger_login_binding_tenant_trigger", table_name="offline_login_bindings")
    op.create_index(
        "idx_offline_login_binding_tenant_scope",
        "offline_login_bindings",
        ["tenant_id", "scope_type", "scope_id"],
    )
    op.execute("ALTER INDEX idx_trigger_login_binding_account RENAME TO idx_offline_login_binding_account")
    op.execute(
        "ALTER INDEX idx_trigger_login_binding_status_expires RENAME TO idx_offline_login_binding_status_expires"
    )
    op.execute(
        "ALTER INDEX idx_trigger_login_binding_registered_domain RENAME TO "
        "idx_offline_login_binding_registered_domain"
    )

    # 7) trigger_id 列退役(全部查询已走 scope 谓词)
    op.drop_column("offline_login_bindings", "trigger_id")


def downgrade():
    # 回滚安全网:M1 之后 service_api 行可能出现,trigger_id 列语义无法承载。
    # 拒绝静默丢数据,要求先人工处置 service_api 行。
    bind = op.get_bind()
    non_trigger_rows = bind.execute(
        sa.text("SELECT COUNT(*) FROM offline_login_bindings WHERE scope_type <> 'trigger'")
    ).scalar()
    if non_trigger_rows:
        raise RuntimeError(
            f"downgrade 拒绝执行: offline_login_bindings 含 {non_trigger_rows} 条非 trigger scope 行,"
            "请先人工清理/迁移这些行再回滚(见 service-api-login-binding TRD §10)"
        )

    # 倒序恢复:先回 trigger_id 列,再回填,再重建旧约束/索引,最后改回表名。
    op.add_column("offline_login_bindings", sa.Column("trigger_id", StringUUID(), nullable=True))
    op.execute("UPDATE offline_login_bindings SET trigger_id = scope_id")
    op.alter_column("offline_login_bindings", "trigger_id", nullable=False)

    op.execute("ALTER INDEX idx_offline_login_binding_registered_domain RENAME TO "
               "idx_trigger_login_binding_registered_domain")
    op.execute("ALTER INDEX idx_offline_login_binding_status_expires RENAME TO "
               "idx_trigger_login_binding_status_expires")
    op.execute("ALTER INDEX idx_offline_login_binding_account RENAME TO idx_trigger_login_binding_account")
    op.drop_index("idx_offline_login_binding_tenant_scope", table_name="offline_login_bindings")
    op.create_index(
        "idx_trigger_login_binding_tenant_trigger",
        "offline_login_bindings",
        ["tenant_id", "trigger_id"],
    )

    op.drop_constraint("unique_offline_login_binding", "offline_login_bindings", type_="unique")
    op.create_unique_constraint(
        "unique_trigger_login_binding",
        "offline_login_bindings",
        ["tenant_id", "trigger_id", "registered_domain"],
    )

    op.drop_column("offline_login_bindings", "scope_id")
    op.drop_column("offline_login_bindings", "scope_type")

    op.execute(
        "ALTER TABLE offline_login_bindings RENAME CONSTRAINT offline_login_bindings_pkey "
        "TO trigger_login_bindings_pkey"
    )
    op.rename_table("offline_login_bindings", "trigger_login_bindings")

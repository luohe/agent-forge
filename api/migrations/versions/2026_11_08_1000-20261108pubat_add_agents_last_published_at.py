"""add agents.last_published_at (ever-published signal)

AgentForge 访问点门控需要「至少发布过一次」的稳定判据:

- ``active_config_snapshot_id``: 创建 Agent 时即写入初始空快照,不可用。
- ``active_config_is_published``: draft-dirty 标志,草稿任何编辑翻回 false,
  不可用。
- ``active_config_has_model``: 表达生效快照是否带模型,与发布历史不同义
  (模型配置未来可能从集中配置下沉到用户侧),不可用。

新增 ``last_published_at`` 由唯一发布入口(AgentRosterService.publish)
写入,语义即发布历史。存量行保持 NULL,视为未发布‐本地存量数据不保留,
无需回填。

Revision ID: 20261108pubat
Revises: 20261107dropmsg
Create Date: 2026-11-08 10:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261108pubat"
down_revision = "20261107dropmsg"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("agents", sa.Column("last_published_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("agents", "last_published_at")

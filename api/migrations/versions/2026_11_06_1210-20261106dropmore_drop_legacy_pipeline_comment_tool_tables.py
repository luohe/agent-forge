"""drop legacy pipeline / workflow-comment / published-app-tool tables

下线 7 张零引用死表，对应 ORM 模型已随老 workflow / RAG-pipeline / 工具链路
摘除（批 14A-K 与本次模型清理）：

- workflow_comment_mentions / workflow_comment_replies / workflow_comments
  老 workflow canvas 评论功能；controller / service / task 均已删除。
- pipeline_built_in_templates / pipeline_customized_templates /
  pipeline_recommended_plugins：老 RAG pipeline 模板与推荐插件；功能已移除。
- tool_published_apps：老"发布 App 为工具"链路（DeprecatedPublishedAppTool）。

仅 workflow_comment_* 三表间有入向外键（replies/mentions -> comments，
mentions -> replies），drop 顺序已按依赖 child-first。forward-only，不回建。

Revision ID: 20261106dropmore
Revises: 20261106dropdead
Create Date: 2026-11-06 12:10:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261106dropmore"
down_revision = "20261106dropdead"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("workflow_comment_mentions")
    op.drop_table("workflow_comment_replies")
    op.drop_table("workflow_comments")
    op.drop_table("pipeline_built_in_templates")
    op.drop_table("pipeline_customized_templates")
    op.drop_table("pipeline_recommended_plugins")
    op.drop_table("tool_published_apps")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

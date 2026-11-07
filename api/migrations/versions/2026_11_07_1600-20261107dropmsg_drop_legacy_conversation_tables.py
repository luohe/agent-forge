"""drop legacy conversation/message chain tables

下线老对话链路的 11 张表（F 批），对应 ORM 模型已在 78da69e0 删除：

- messages 及其附属：message_agent_thoughts / message_feedbacks /
  message_files / message_annotations / message_chains
- conversations 及其附属：saved_messages / pinned_conversations
- app_annotation_hit_histories：annotation 命中历史随 message 链下线
  （app_annotation_settings 保留）
- tool_conversation_variables：工具会话变量随会话链下线

keep：end_users / app_model_configs / trigger_* / human_input 相关 /
workflow_conversation_variables（ConversationVariable，AgentForge runtime
会话变量表）及全部 RBAC/账号/租户/知识库/插件/MCP 表。

外键方向：message_* → messages → conversations，saved/pinned → conversations，
故按 child-first 顺序 drop。全库无指向这些表的 FK 约束（migration 历史从未
建立），drop_table 即安全。forward-only，不回建。

Revision ID: 20261107dropmsg
Revises: 20261107droptts
Create Date: 2026-11-07 16:00:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261107dropmsg"
down_revision = "20261107droptts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # child-first：message 附属表
    op.drop_table("message_agent_thoughts")
    op.drop_table("message_feedbacks")
    op.drop_table("message_files")
    op.drop_table("message_annotations")
    op.drop_table("message_chains")

    # 对话主体表
    op.drop_table("messages")

    # conversation 附属表
    op.drop_table("saved_messages")
    op.drop_table("pinned_conversations")
    op.drop_table("tool_conversation_variables")
    op.drop_table("app_annotation_hit_histories")

    # conversations 根表
    op.drop_table("conversations")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

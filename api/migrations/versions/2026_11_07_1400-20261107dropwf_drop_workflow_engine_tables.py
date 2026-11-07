"""drop legacy workflow engine tables and columns

下线 workflow engine 的 10 张表与 3 处无主引用列（E 批），对应 ORM 模型
已删除（models/workflow.py 仅剩保留表 workflow_conversation_variables ）：

- workflows / workflow_runs / workflow_node_executions /
  workflow_node_execution_offload：workflow 定义与执行历史
- workflow_app_logs / workflow_archive_logs / workflow_run_archive_bundles：
  运行日志与归档链路（retention 系统已退役）
- workflow_pauses / workflow_pause_reasons：human-input 暂停状态机
- tool_workflow_providers：workflow-as-tool 发布产物

列与索引：
- apps.workflow_id（app → workflow 定义引用，已无读写方）
- messages.workflow_run_id 及 message_workflow_run_id_idx 索引
- customized_snippets.workflow_id（snippet → workflow 发布引用）

keep：workflow_conversation_variables（ConversationVariable，AgentForge
runtime 会话变量表）。

外键方向：offload → node_executions、run 附属表（logs/bundles/pauses）→
workflow_runs → workflows，故按 child-first 顺序 drop。forward-only，不回建。

Revision ID: 20261107dropwf
Revises: 20261107dropdraftvars
Create Date: 2026-11-07 14:00:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261107dropwf"
down_revision = "20261107dropdraftvars"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 无主引用列与索引
    op.drop_column("customized_snippets", "workflow_id")
    op.drop_index("message_workflow_run_id_idx", table_name="messages")
    op.drop_column("messages", "workflow_run_id")
    op.drop_column("apps", "workflow_id")

    # child-first 删表
    op.drop_table("workflow_node_execution_offload")
    op.drop_table("workflow_node_executions")
    op.drop_table("workflow_run_archive_bundles")
    op.drop_table("workflow_archive_logs")
    op.drop_table("workflow_app_logs")
    op.drop_table("workflow_pauses")
    op.drop_table("workflow_pause_reasons")
    op.drop_table("workflow_runs")
    op.drop_table("workflows")
    op.drop_table("tool_workflow_providers")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

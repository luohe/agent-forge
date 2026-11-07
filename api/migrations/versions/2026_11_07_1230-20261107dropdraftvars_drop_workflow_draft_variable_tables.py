"""drop workflow_draft_variables and workflow_draft_variable_files tables

下线 2 张零引用死表，对应 ORM 模型（WorkflowDraftVariable /
WorkflowDraftVariableFile）已随 workflow engine 下线而删除：

- workflow_draft_variables：draft 变量草稿。写入方为已删除的
  WorkflowDraftVariableService（import_app 链路曾调用
  delete_app_workflow_variables / 变量回填），读取方为已删除的 draft 变量
  查询接口。整条读写链均已删除。
- workflow_draft_variable_files：draft 变量大值 offload 到外部存储的元数据，
  仅被 workflow_draft_variables.file_id 引用，无独立读写方。

外键方向：workflow_draft_variables.file_id → workflow_draft_variable_files.id，
故 child-first 删除（先 draft_variables，后 draft_variable_files）。
两表另有 workflow_draft_variable_files.upload_file_id → upload_files.id，
但 upload_files 不在本次下线范围，drop_table 不受影响。forward-only，不回建。

Revision ID: 20261107dropdraftvars
Revises: 20261107dropexplore
Create Date: 2026-11-07 12:30:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261107dropdraftvars"
down_revision = "20261107dropexplore"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("workflow_draft_variables")
    op.drop_table("workflow_draft_variable_files")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

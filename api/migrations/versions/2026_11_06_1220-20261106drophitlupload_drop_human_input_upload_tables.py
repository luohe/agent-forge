"""drop human input upload association tables

下线 2 张零引用死表，对应 ORM 模型（HumanInputFormUploadToken /
HumanInputFormUploadFile）已随 human-input 文件上传链路下线而删除：

- human_input_form_upload_files：表单与已上传文件的关联表；无业务代码引用。
- human_input_form_upload_tokens：表单上传授权 token 表；唯一"引用"来自一个
  已删除的 broken test（其 import 的 human_input_file_upload_service 已不存在）。

两张表间无外键约束（模型层为纯字段 + Python 层 relationship），drop 顺序
按语义 child-first（files 先于 tokens）。forward-only，不回建。

Revision ID: 20261106drophitlupload
Revises: 20261106dropmore
Create Date: 2026-11-06 12:20:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261106drophitlupload"
down_revision = "20261106dropmore"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("human_input_form_upload_files")
    op.drop_table("human_input_form_upload_tokens")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

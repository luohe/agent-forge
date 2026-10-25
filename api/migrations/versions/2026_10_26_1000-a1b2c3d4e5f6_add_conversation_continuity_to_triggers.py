"""add conversation continuity columns to app_triggers and workflow_trigger_logs

引入 trigger-session-continuity P1 数据契约:

1. ``app_triggers`` 新增三列,承载配置者选定的会话策略:
   - ``conversation_key_mode``: "none" / "trigger" / "extract",NULL 视为 "none"
     (完全向现状回退:每次触发一路新 session)。
   - ``conversation_key_extractor``: JSONB,webhook 类型的字段抽取 DSL
     (决策 10 受限 jsonpath chain + fallback)。
   - ``continuity_window_seconds``: INT,反查窗口秒数,NULL 视为 1800。

2. ``workflow_trigger_logs`` 新增三列,用于审计每次触发的 resume 归因:
   - ``conversation_key``: 本次触发解析出的 namespaced conversation_key。
   - ``resume_attempted``: 是否尝试 resume。
   - ``resume_outcome``: 归因枚举(success / failed_no_hint / ...)。

3. 新增索引 ``idx_workflow_trigger_logs_conversation_resume``
   支持 facade.find_session_by_conversation_key 的反查。

所有列默认 NULL,既有行不受影响,完全向后兼容。

Revision ID: a1b2c3d4e5f6
Revises: 20261025trlgb
Create Date: 2026-10-26 10:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "a1b2c3d4e5f6"
down_revision = "20261025trlgb"
branch_labels = None
depends_on = None


def upgrade():
    # ---- app_triggers: 会话策略配置列 ----
    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "conversation_key_mode",
                sa.String(length=32),
                nullable=True,
                comment='Conversation strategy: "none" (default per-trigger-new) / "trigger" (one main thread) / "extract" (webhook jsonpath chain)',
            )
        )
        batch_op.add_column(
            sa.Column(
                "conversation_key_extractor",
                sa.JSON(),
                nullable=True,
                comment="Webhook field-extraction DSL: sources[] + fallback + optional template",
            )
        )
        batch_op.add_column(
            sa.Column(
                "continuity_window_seconds",
                sa.Integer(),
                nullable=True,
                comment="Reverse-lookup window in seconds; NULL treated as 1800",
            )
        )

    # ---- workflow_trigger_logs: 审计列 ----
    with op.batch_alter_table("workflow_trigger_logs", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "conversation_key",
                sa.String(length=255),
                nullable=True,
                comment="Namespaced conversation key for this trigger firing",
            )
        )
        batch_op.add_column(
            sa.Column(
                "resume_attempted",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
                comment="Whether resume was attempted in this firing",
            )
        )
        batch_op.add_column(
            sa.Column(
                "resume_outcome",
                sa.String(length=32),
                nullable=True,
                comment="Attribution enum: success / failed_no_hint / failed_conversation_not_found / failed_session_not_found / failed_transcript_missing / failed_timeout_window / failed_concurrency / failed_runtime_error / skipped_by_user",
            )
        )

    # ---- 反查索引 ----
    # 支持 agent_session_continuity.find_session_by_conversation_key:
    # WHERE tenant_id=? AND app_id=? AND conversation_key=? AND status='succeeded'
    #   AND finished_at>=cutoff ORDER BY finished_at DESC LIMIT 1
    # conversation_key 已含 trigger 命名空间,不需要单独的 trigger_id 列
    op.create_index(
        "idx_workflow_trigger_logs_conversation_resume",
        "workflow_trigger_logs",
        ["app_id", "conversation_key", "status", sa.text("finished_at DESC")],
        unique=False,
    )


def downgrade():
    op.drop_index(
        "idx_workflow_trigger_logs_conversation_resume",
        table_name="workflow_trigger_logs",
    )

    with op.batch_alter_table("workflow_trigger_logs", schema=None) as batch_op:
        batch_op.drop_column("resume_outcome")
        batch_op.drop_column("resume_attempted")
        batch_op.drop_column("conversation_key")

    with op.batch_alter_table("app_triggers", schema=None) as batch_op:
        batch_op.drop_column("continuity_window_seconds")
        batch_op.drop_column("conversation_key_extractor")
        batch_op.drop_column("conversation_key_mode")

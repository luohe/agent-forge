"""seed shared agent config drafts from the active snapshot

Save now writes the shared draft and leaves the published snapshot in place.
Existing agents only have a snapshot, so preview would otherwise fall back to
whatever the pointer currently names. Copy that snapshot into the shared draft
first. Then clear ``active_config_has_model`` on agents that were never
published: older saves set that flag without publishing, and production now
treats it as the runnable-snapshot gate.

Agents that were already published keep the current snapshot as their published
baseline. A save that previously moved the pointer cannot be rolled back to the
pre-save version.

Downgrade does not delete drafts or restore the flag. Drafts may have been
edited after this migration, and the cleared flag cannot be told apart from
agents that were never runnable.

Revision ID: b7d1e4a9c2f6
Revises: 8e3c4f5a6b7d
Create Date: 2026-10-14

"""

import sqlalchemy as sa
from alembic import op

revision = "b7d1e4a9c2f6"
down_revision = "8e3c4f5a6b7d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    # PostgreSQL 的 uuidv7() SQL 函数由 2025_07_02 迁移创建；MySQL 无等价内置函数，
    # 用 UUID() 保证唯一性即可（新数据仍由应用层生成 uuidv7，时序语义不受影响）。
    id_generator = "uuidv7()" if conn.dialect.name == "postgresql" else "UUID()"
    op.execute(
        sa.text(
            f"""
            INSERT INTO agent_config_drafts (
                id,
                tenant_id,
                agent_id,
                draft_type,
                account_id,
                draft_owner_key,
                base_snapshot_id,
                config_snapshot,
                created_by,
                updated_by,
                created_at,
                updated_at
            )
            SELECT
                {id_generator},
                a.tenant_id,
                a.id,
                'draft',
                NULL,
                '',
                a.active_config_snapshot_id,
                s.config_snapshot,
                a.created_by,
                a.updated_by,
                CURRENT_TIMESTAMP,
                CURRENT_TIMESTAMP
            FROM agents a
            JOIN agent_config_snapshots s ON s.id = a.active_config_snapshot_id
            WHERE NOT EXISTS (
                SELECT 1
                FROM agent_config_drafts d
                WHERE d.tenant_id = a.tenant_id
                  AND d.agent_id = a.id
                  AND d.draft_type = 'draft'
                  AND d.draft_owner_key = ''
                  AND d.account_id IS NULL
            )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE agents
            SET active_config_has_model = FALSE
            WHERE active_config_is_published = FALSE
              AND active_config_has_model = TRUE
            """
        )
    )


def downgrade() -> None:
    pass

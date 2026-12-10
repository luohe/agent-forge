"""add display fields to skill_bindings

Revision ID: e1f2a3b4c5d6
Revises: d8e9f0a1b2c3
Create Date: 2026-12-10 17:10:00.000000

SkillHub / 上传绑定列表需要 title、author、description；不从 SKILL.md name 硬推中文标题。
"""

import sqlalchemy as sa
from alembic import op

revision = "e1f2a3b4c5d6"
down_revision = "d8e9f0a1b2c3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("skill_bindings", sa.Column("title", sa.String(length=255), nullable=True))
    op.add_column("skill_bindings", sa.Column("author", sa.String(length=255), nullable=True))
    op.add_column("skill_bindings", sa.Column("description", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("skill_bindings", "description")
    op.drop_column("skill_bindings", "author")
    op.drop_column("skill_bindings", "title")

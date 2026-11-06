"""drop dead Dify app tables: api_requests / operation_logs / exporle_banners

三类 ORM 模型 ApiRequest / OperationLog / ExporleBanner（及枚举 BannerStatus）
已随老 Dify app/webapp 链路下线（批 14A-K）。扫描确认三表零活引用、无入向
外键，drop 安全。forward-only，不回建。

Revision ID: 20261106dropdead
Revises: 20261105olbkey
Create Date: 2026-11-06 12:00:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261106dropdead"
down_revision = "20261105olbkey"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("api_requests")
    op.drop_table("operation_logs")
    op.drop_table("exporle_banners")


def downgrade() -> None:
    # forward-only：三类 ORM 模型已删除，无法且无需回建 schema。
    pass

"""drop text_to_speech column from app_model_configs

下线 TTS（text-to-speech）应用功能：AppModelConfig 已无 text_to_speech
字段读写方（feature/config 映射、UI 面板、TTS 服务调用均已删除），
对应 ORM 列一并删除。

仅删列、不涉及其他表。forward-only，不回建。

Revision ID: 20261107droptts
Revises: 20261107dropwf
Create Date: 2026-11-07 15:00:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261107droptts"
down_revision = "20261107dropwf"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("app_model_configs", "text_to_speech")

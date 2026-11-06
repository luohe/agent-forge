"""drop legacy explore / installed-app / trial-app tables

下线 4 张零引用死表，对应 ORM 模型（InstalledApp / RecommendedApp /
TrialApp / AccountTrialAppRecord）已随 explore / installed-apps / try-app
链路下线而删除：

- installed_apps：只写不读。写路径为 create_installed_app_when_app_created
  事件与 agent_roster_service._ensure_installed_app，均无任何读取方（console
  sidebar 的 agent 列表读 Agent 表而非本表）。两条写路径已删除。
- recommended_apps：无写入方，唯一读取方为已删除的 get_app_model_with_trial
  死装饰器 → RecommendedAppService 链。整条链已删除。
- trial_apps / account_trial_app_records：仅被已删除的
  RecommendedAppService 与 _load_app_model_with_trial 引用，无其他读写方。

四表均无入向外键（模型层为纯字段 + Python 层 relationship），drop 顺序
不受依赖约束，仍按语义 child-first（trial 记录先于 trial 注册）。forward-only，
不回建。

Revision ID: 20261107dropexplore
Revises: 20261106drophitlupload
Create Date: 2026-11-07 12:00:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision = "20261107dropexplore"
down_revision = "20261106drophitlupload"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("account_trial_app_records")
    op.drop_table("trial_apps")
    op.drop_table("recommended_apps")
    op.drop_table("installed_apps")


def downgrade() -> None:
    # forward-only：对应 ORM 模型已删除，无法且无需回建 schema。
    pass

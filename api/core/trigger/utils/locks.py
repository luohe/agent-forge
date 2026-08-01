"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger locks utils 将由 Agent Engine 分布式锁替代。
当前为 stub，保留接口定义避免 import 报错。
"""

from collections.abc import Sequence


def build_trigger_refresh_lock_key(tenant_id: str, subscription_id: str) -> str:
    """Stub: 构建 trigger 刷新锁 key，待 Agent Engine 对接后移除"""
    return ""


def build_trigger_refresh_lock_keys(pairs: Sequence[tuple[str, str]]) -> list[str]:
    """Stub: 批量构建 trigger 刷新锁 key，待 Agent Engine 对接后移除"""
    return []

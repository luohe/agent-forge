"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger constants 将由 Agent Engine 事件系统替代。
当前为 stub，保留常量定义避免 import 报错。
"""

TRIGGER_PLUGIN_NODE_TYPE = ""
TRIGGER_SCHEDULE_NODE_TYPE = ""
TRIGGER_WEBHOOK_NODE_TYPE = ""
TRIGGER_NODE_TYPES: list[str] = []


def is_trigger_node_type(node_type: str) -> bool:
    """Stub: 判断是否为 trigger 节点类型，待 Agent Engine 对接后移除"""
    return False

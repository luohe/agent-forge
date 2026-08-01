"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger debug event_selectors 将由 Agent Engine 调试系统替代。
当前为 stub，保留接口定义避免 import 报错。
"""


class TriggerDebugEvent:
    """Stub: Trigger 调试事件类型，待 Agent Engine 对接后移除"""

    pass


class TriggerDebugEventPoller:
    """Stub: Trigger 调试事件轮询器，待 Agent Engine 对接后移除"""

    pass


class PluginTriggerDebugEventPoller:
    """Stub: 插件 Trigger 调试事件轮询器，待 Agent Engine 对接后移除"""

    pass


class WebhookTriggerDebugEventPoller:
    """Stub: Webhook Trigger 调试事件轮询器，待 Agent Engine 对接后移除"""

    pass


def create_event_poller(*args, **kwargs):
    """Stub: 创建事件轮询器，待 Agent Engine 对接后移除"""
    return None


def select_trigger_debug_events(*args, **kwargs):
    """Stub: 选择 trigger 调试事件，待 Agent Engine 对接后移除"""
    return []

"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger debug events 将由 Agent Engine 调试系统替代。
当前为 stub，保留接口定义避免 import 报错。
"""


class BaseDebugEvent:
    """Stub: 基础调试事件，待 Agent Engine 对接后移除"""

    pass


class PluginTriggerDebugEvent:
    """Stub: 插件触发器调试事件，待 Agent Engine 对接后移除"""

    pass


class ScheduleDebugEvent:
    """Stub: 定时触发器调试事件，待 Agent Engine 对接后移除"""

    pass


class WebhookDebugEvent:
    """Stub: Webhook 调试事件，待 Agent Engine 对接后移除"""

    pass


def build_plugin_pool_key(*args, **kwargs) -> str:
    """Stub: 构建插件调试池 key，待 Agent Engine 对接后移除"""
    return ""


def build_webhook_pool_key(*args, **kwargs) -> str:
    """Stub: 构建 Webhook 调试池 key，待 Agent Engine 对接后移除"""
    return ""

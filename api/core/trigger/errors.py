"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger errors 将由 Agent Engine 错误体系替代。
当前为 stub，保留异常类定义避免 import 报错。
"""


class EventIgnoreError(Exception):
    """Stub: 事件忽略异常，待 Agent Engine 对接后移除"""

    pass


class TriggerInvokeError(Exception):
    """Stub: Trigger 调用异常，待 Agent Engine 对接后移除"""

    pass


class TriggerPluginInvokeError(Exception):
    """Stub: Trigger 插件调用异常，待 Agent Engine 对接后移除"""

    pass


class TriggerProviderCredentialValidationError(Exception):
    """Stub: Trigger 凭证校验异常，待 Agent Engine 对接后移除"""

    pass

"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger encryption utils 将由 Agent Engine 凭证管理替代。
当前为 stub，保留接口定义避免 import 报错。
"""


def masked_credentials(*args, **kwargs):
    """Stub: 掩码凭证，待 Agent Engine 对接后移除"""
    return {}


def create_trigger_provider_encrypter_for_properties(*args, **kwargs):
    """Stub: 创建属性加密器，待 Agent Engine 对接后移除"""
    return None


def create_trigger_provider_encrypter_for_subscription(*args, **kwargs):
    """Stub: 创建订阅加密器，待 Agent Engine 对接后移除"""
    return None


def delete_cache_for_subscription(*args, **kwargs):
    """Stub: 删除订阅缓存，待 Agent Engine 对接后移除"""
    pass

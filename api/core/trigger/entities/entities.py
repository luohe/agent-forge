"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger entities 将由 Agent Engine 实体定义替代。
当前为 stub，保留接口定义避免 import 报错。
"""

from pydantic import BaseModel


class EventIdentity(BaseModel):
    pass


class EventParameter(BaseModel):
    pass


class TriggerProviderEntity(BaseModel):
    pass


class Subscription(BaseModel):
    pass


class SubscriptionBuilder(BaseModel):
    pass


class SubscriptionBuilderUpdater(BaseModel):
    pass


class SubscriptionConstructor(BaseModel):
    pass


class RequestLog(BaseModel):
    pass

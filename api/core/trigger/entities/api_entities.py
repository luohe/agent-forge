"""
TODO: 对接 Agent Engine (Node.js:5050)
trigger API entities 将由 Agent Engine API 实体定义替代。
当前为 stub，保留接口定义避免 import 报错。
"""

from pydantic import BaseModel


class EventApiEntity(BaseModel):
    pass


class TriggerProviderApiEntity(BaseModel):
    pass


class TriggerProviderSubscriptionApiEntity(BaseModel):
    pass


class SubscriptionBuilderApiEntity(BaseModel):
    pass

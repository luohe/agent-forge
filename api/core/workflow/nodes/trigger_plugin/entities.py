from pydantic import BaseModel


class TriggerEventNodeData(BaseModel):
    class Config:
        from_attributes = True

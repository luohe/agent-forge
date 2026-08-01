from typing import Any

from pydantic import BaseModel, Field

from core.tools.entities.tool_entities import ToolProviderType


class AgentToolEntity(BaseModel):
    """
    Agent Tool Entity.

    Describes a tool binding used by agent-mode applications.
    Relocated from core.agent.entities after the agent module was removed.
    """

    provider_type: ToolProviderType
    provider_id: str
    tool_name: str
    tool_parameters: dict[str, Any] = Field(default_factory=dict)
    plugin_unique_identifier: str | None = None
    credential_id: str | None = None

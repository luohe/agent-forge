"""Agent strategy provider entities.

Relocated from core.agent.plugin_entities after the agent module was removed.
These classes are used by the plugin system to describe agent strategy providers.
"""

from pydantic import BaseModel, Field

from core.tools.entities.tool_entities import ToolProviderIdentity


class AgentStrategyProviderIdentity(ToolProviderIdentity):
    """
    Inherits from ToolProviderIdentity, without any additional fields.
    """

    pass


class AgentStrategyProviderEntity(BaseModel):
    identity: AgentStrategyProviderIdentity
    plugin_id: str | None = Field(None, description="The id of the plugin")

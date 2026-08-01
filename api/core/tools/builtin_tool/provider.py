"""Stub: BuiltinToolProviderController.

The real implementation was removed during AgentForge architecture simplification.
This stub satisfies import and inheritance requirements from:
  - core.tools.tool_manager
  - core.tools.tool_label_manager
  - core.tools.plugin_tool.provider (inherits this class)
  - core.workflow.generator.tool_catalogue
  - services.tools.tools_transform_service
  - services.tools.builtin_tools_manage_service
"""

from __future__ import annotations

from typing import Any

from core.tools.__base.tool import Tool
from core.tools.__base.tool_provider import ToolProviderController
from core.tools.entities.tool_entities import ToolProviderEntity, ToolProviderType


class BuiltinToolProviderController(ToolProviderController["ToolProviderEntity", "Tool | None"]):
    """Stub provider controller for built-in tools.

    PluginToolProviderController inherits from this class, so its interface
    must be present even though the original file-system-based tool loading
    logic has been removed.
    """

    need_credentials: bool = False

    def __init__(self, entity: ToolProviderEntity | None = None, **kwargs: Any):
        if entity is not None:
            super().__init__(entity)
        # When subclass (PluginToolProviderController) calls with its own init
        # and sets self.entity directly, we skip super().__init__.

    def get_tool(self, tool_name: str) -> Tool | None:
        """Return a tool by name. Stub always returns None."""
        raise NotImplementedError("BuiltinToolProviderController.get_tool has been removed")

    def get_tools(self) -> list[Tool]:
        """Return all tools provided by this provider. Stub returns empty list."""
        raise NotImplementedError("BuiltinToolProviderController.get_tools has been removed")

    @property
    def provider_type(self) -> ToolProviderType:
        return ToolProviderType.BUILT_IN

    def get_credentials_schema_by_type(self, credential_type: Any) -> list[Any]:
        """Return credential schema filtered by type. Stub raises."""
        raise NotImplementedError("BuiltinToolProviderController.get_credentials_schema_by_type has been removed")

    def _validate_credentials(self, user_id: str, credentials: dict[str, Any]) -> None:
        """Validate provider credentials. Stub raises."""
        raise NotImplementedError("BuiltinToolProviderController._validate_credentials has been removed")

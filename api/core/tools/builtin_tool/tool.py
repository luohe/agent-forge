"""Stub: BuiltinTool.

The real implementation was removed during AgentForge architecture simplification.
This stub satisfies import requirements from core.tools.tool_manager.
"""

from __future__ import annotations

from typing import Any

from core.tools.__base.tool import Tool
from core.tools.__base.tool_runtime import ToolRuntime
from core.tools.entities.tool_entities import ToolEntity, ToolProviderType


class BuiltinTool(Tool):
    """Stub tool class for built-in tools.

    Used as a type annotation in ToolManager.get_tool_runtime return type.
    """

    def __init__(self, entity: ToolEntity | None = None, runtime: ToolRuntime | None = None, **kwargs: Any):
        if entity is not None and runtime is not None:
            super().__init__(entity=entity, runtime=runtime)

    def tool_provider_type(self) -> ToolProviderType:
        return ToolProviderType.BUILT_IN

    def _invoke(self, **kwargs: Any) -> Any:
        raise NotImplementedError("BuiltinTool._invoke has been removed")

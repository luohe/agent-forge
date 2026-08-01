"""Stub: BuiltinToolProviderSort.

The real implementation was removed during AgentForge architecture simplification.
This stub satisfies import requirements from:
  - core.tools.tool_manager
  - controllers.console.workspace.plugin
  - services.tools.builtin_tools_manage_service
"""

from __future__ import annotations

from typing import TypeVar

T = TypeVar("T")


class BuiltinToolProviderSort:
    """Stub sort helper for built-in tool providers.

    The original implementation sorted providers by a predefined position list.
    Since all built-in providers have been removed, this is now a no-op passthrough.
    """

    @staticmethod
    def sort(providers: list[T]) -> list[T]:
        """Return providers as-is (no built-in position ordering needed)."""
        return providers

"""Stub: core.external_data_tool.base

Provides ExternalDataTool base class for import compatibility.
"""

from __future__ import annotations

from typing import Any

from core.extension.extensible import Extensible, ExtensionModule


class ExternalDataTool(Extensible):
    """Base class for external data tool extensions.

    The real implementation was removed. This stub allows:
    - core.extension.extension to reference the class in module_classes
    """

    module = ExtensionModule.EXTERNAL_DATA_TOOL
    name: str = ""

    def __init__(self, tenant_id: str = "", config: dict[str, Any] | None = None):
        super().__init__(tenant_id=tenant_id, config=config)

    def query(self, inputs: dict[str, Any], query: str = "") -> str:
        """Query external data tool. Stub raises."""
        raise NotImplementedError("ExternalDataTool.query has been removed")

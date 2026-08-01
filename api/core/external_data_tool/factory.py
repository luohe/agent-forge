"""Stub: core.external_data_tool.factory

Provides ExternalDataToolFactory for import compatibility.
"""

from __future__ import annotations

from typing import Any


class ExternalDataToolFactory:
    """Factory for creating external data tool instances.

    The real implementation was removed. This stub allows:
    - core.app.app_config.easy_ui_based_app.variables.manager to call validate_config
    """

    @staticmethod
    def validate_config(name: str, tenant_id: str, config: dict[str, Any]) -> None:
        """Validate external data tool config. Stub raises."""
        raise NotImplementedError("ExternalDataToolFactory.validate_config has been removed")

    @staticmethod
    def create(name: str, tenant_id: str, config: dict[str, Any]) -> Any:
        """Create an external data tool instance. Stub raises."""
        raise NotImplementedError("ExternalDataToolFactory.create has been removed")

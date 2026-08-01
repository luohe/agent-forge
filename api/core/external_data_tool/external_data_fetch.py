"""Stub: core.external_data_tool.external_data_fetch

Provides ExternalDataFetch for import compatibility.
"""

from __future__ import annotations

from typing import Any


class ExternalDataFetch:
    """Handles fetching data from external data tools.

    The real implementation was removed. This stub allows:
    - core.app.apps.base_app_runner to import the class
    """

    @staticmethod
    def fetch(
        tenant_id: str = "",
        app_id: str = "",
        variable: str = "",
        inputs: dict[str, Any] | None = None,
        query: str = "",
    ) -> dict[str, Any]:
        """Fetch external data. Stub raises."""
        raise NotImplementedError("ExternalDataFetch.fetch has been removed")

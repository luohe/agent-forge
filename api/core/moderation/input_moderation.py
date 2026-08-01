"""Stub: core.moderation.input_moderation

Provides InputModeration for import compatibility.
"""

from __future__ import annotations

from typing import Any


class InputModeration:
    """Handles input content moderation checks.

    The real implementation was removed. This stub allows:
    - core.app.apps.base_app_runner to import the class
    - core.app.apps.advanced_chat.app_runner to import the class
    """

    @staticmethod
    def check(
        app_id: str = "",
        tenant_id: str = "",
        app_config: Any = None,
        inputs: dict[str, Any] | None = None,
        query: str = "",
    ) -> Any:
        """Check inputs for moderation violations. Stub raises."""
        raise NotImplementedError("InputModeration.check has been removed")

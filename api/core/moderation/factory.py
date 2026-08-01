"""Stub: core.moderation.factory

Provides ModerationFactory for import compatibility.
"""

from __future__ import annotations

from typing import Any


class ModerationFactory:
    """Factory for creating moderation instances.

    The real implementation was removed. This stub allows:
    - core.app.app_config.common.sensitive_word_avoidance.manager to call validate_config
    """

    @staticmethod
    def validate_config(name: str, tenant_id: str, config: dict[str, Any]) -> None:
        """Validate moderation config. Stub is a no-op."""
        raise NotImplementedError("ModerationFactory.validate_config has been removed")

    @staticmethod
    def create(name: str, tenant_id: str, config: dict[str, Any]) -> Any:
        """Create a moderation instance. Stub raises."""
        raise NotImplementedError("ModerationFactory.create has been removed")

"""Stub: core.moderation.base

Provides Moderation base class and ModerationError for import compatibility.
"""

from __future__ import annotations

from typing import Any

from core.extension.extensible import Extensible, ExtensionModule


class ModerationError(Exception):
    """Raised when content moderation blocks input or output."""

    pass


class Moderation(Extensible):
    """Base class for moderation extensions.

    The real implementation was removed. This stub allows:
    - core.extension.extension to reference the class in module_classes
    - core.app.apps.advanced_chat.app_runner to catch ModerationError
    """

    module = ExtensionModule.MODERATION
    name: str = ""

    def __init__(self, tenant_id: str = "", config: dict[str, Any] | None = None):
        super().__init__(tenant_id=tenant_id, config=config)

    def moderation_for_inputs(self, inputs: dict[str, Any], query: str = "") -> Any:
        raise NotImplementedError("Moderation.moderation_for_inputs has been removed")

    def moderation_for_outputs(self, text: str) -> Any:
        raise NotImplementedError("Moderation.moderation_for_outputs has been removed")

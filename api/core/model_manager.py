"""Compatibility boundary for the removed model manager.

The legacy Dify model runtime was removed from the active AgentForge path. Keep
these symbols importable so retained modules fail with a clear error instead of
an AttributeError or an inert stub object.
"""

from __future__ import annotations

from typing import Any, NoReturn

_REMOVED_MESSAGE = "Legacy model manager has been removed; route model execution through the AgentForge runtime"


def _removed() -> NoReturn:
    raise NotImplementedError(_REMOVED_MESSAGE)


class ModelInstance:
    """Fail-fast placeholder for the removed legacy model instance."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _removed()


class ModelManager:
    """Fail-fast placeholder for the removed legacy model manager."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _removed()

    @classmethod
    def for_tenant(cls, *args: Any, **kwargs: Any) -> NoReturn:
        _removed()


class LBModelManager:
    """Fail-fast placeholder for the removed load-balancing model manager."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _removed()

    @staticmethod
    def get_config_in_cooldown_and_ttl(*args: Any, **kwargs: Any) -> NoReturn:
        _removed()

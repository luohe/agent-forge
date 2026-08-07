"""Fail-fast stub for the removed plugin trigger provider controller.

Exit condition: AgentForge event system implements plugin trigger providers.
"""

from typing import Any, NoReturn


_REMOVED_MESSAGE = (
    "PluginTriggerProviderController has been removed; "
    "plugin trigger providers require AgentForge event system"
)


def _removed() -> NoReturn:
    raise NotImplementedError(_REMOVED_MESSAGE)


class PluginTriggerProviderController:
    """Fail-fast placeholder for the removed plugin trigger provider controller."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _removed()

    def __getattr__(self, name: str) -> NoReturn:
        _removed()

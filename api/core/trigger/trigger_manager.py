"""Fail-fast stub for the removed trigger manager.

The legacy TriggerManager orchestrated workflow triggers (webhook, schedule,
plugin). It was removed along with the workflow engine.

Exit condition: AgentForge event system implements trigger orchestration.
"""

from typing import Any, NoReturn


_REMOVED_MESSAGE = (
    "TriggerManager has been removed; trigger orchestration requires AgentForge event system"
)


def _removed() -> NoReturn:
    raise NotImplementedError(_REMOVED_MESSAGE)


class TriggerManager:
    """Fail-fast placeholder for the removed trigger manager."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        _removed()

    def __getattr__(self, name: str) -> NoReturn:
        _removed()

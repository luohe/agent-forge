"""Compatibility boundary for the removed token-buffer memory.

Claude Agent SDK will own AgentForge conversation context. This placeholder is
kept importable so legacy Dify paths fail loudly when reached at runtime.
"""

from __future__ import annotations

from typing import Any, NoReturn


class TokenBufferMemory:
    """Fail-fast placeholder for the removed legacy token-buffer memory."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._removed()

    @staticmethod
    def _removed() -> NoReturn:
        raise NotImplementedError(
            "Legacy token-buffer memory has been removed; route conversation context through the AgentForge runtime"
        )

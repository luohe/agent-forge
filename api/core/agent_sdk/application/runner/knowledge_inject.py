"""Outcome of the eager knowledge fetch that runs before an SDK session connects."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class KnowledgeInjectStatus(StrEnum):
    INJECTED = "injected"
    SKIPPED = "skipped"
    EMPTY = "empty"
    FAILED = "failed"


@dataclass(frozen=True)
class KnowledgeInjectOutcome:
    """Terminal eager-knowledge result carried back to the session actor.

    ``skipped`` means this launch had nothing to retrieve. ``empty`` means the
    retrieval ran and produced no prompt text. ``failed`` carries a short reason
    such as ``budget_timeout``.
    """

    status: KnowledgeInjectStatus
    reason: str | None = None

    @classmethod
    def skipped(cls) -> KnowledgeInjectOutcome:
        return cls(KnowledgeInjectStatus.SKIPPED)

    @classmethod
    def injected(cls) -> KnowledgeInjectOutcome:
        return cls(KnowledgeInjectStatus.INJECTED)

    @classmethod
    def empty(cls) -> KnowledgeInjectOutcome:
        return cls(KnowledgeInjectStatus.EMPTY)

    @classmethod
    def failed(cls, reason: str) -> KnowledgeInjectOutcome:
        return cls(KnowledgeInjectStatus.FAILED, reason)

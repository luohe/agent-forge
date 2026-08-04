"""Compatibility boundary for the removed WorkflowService."""

from __future__ import annotations

from typing import Any, NoReturn


class WorkflowService:
    """Fail fast when legacy workflow management is reached at runtime."""

    def get_published_workflow(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError("Workflow management has been removed")

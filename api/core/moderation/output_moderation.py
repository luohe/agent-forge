"""Stub: core.moderation.output_moderation

Provides OutputModeration and ModerationRule for import compatibility.
"""

from __future__ import annotations

from typing import Any


class ModerationRule:
    """Defines a moderation rule configuration.

    The real implementation was removed. This stub allows:
    - core.app.task_pipeline.based_generate_task_pipeline to reference the type
    """

    type: str = ""
    config: dict[str, Any] = {}

    def __init__(self, **kwargs: Any):
        for k, v in kwargs.items():
            setattr(self, k, v)


class OutputModeration:
    """Handles output content moderation in streaming pipelines.

    The real implementation was removed. This stub allows:
    - core.app.task_pipeline.based_generate_task_pipeline to import the class
    """

    def __init__(self, **kwargs: Any):
        pass

    def should_direct_output(self) -> bool:
        """Check if output should be directly passed. Stub returns False."""
        return False

    def get_final_output(self) -> str:
        """Get moderated output text. Stub returns empty string."""
        return ""

    def moderation_completion(self, model_output: str, public_event: bool = False) -> Any:
        """Run moderation on completed output. Stub is a no-op."""
        raise NotImplementedError("OutputModeration.moderation_completion has been removed")

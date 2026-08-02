from __future__ import annotations

from typing import Any


class TriggerService:
    @staticmethod
    def sync_plugin_trigger_for_workflow(*args: Any, **kwargs: Any) -> None:
        pass

    @staticmethod
    def dispatch_trigger(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Workflow trigger service removed")

    @staticmethod
    def sync_trigger_subscriptions(*args: Any, **kwargs: Any) -> None:
        pass

    @staticmethod
    def delete_trigger_subscriptions(*args: Any, **kwargs: Any) -> None:
        pass

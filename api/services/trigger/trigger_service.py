from __future__ import annotations

from typing import Any, NoReturn


class TriggerService:
    @staticmethod
    def _removed() -> NoReturn:
        raise NotImplementedError("Workflow trigger service has been removed")

    @staticmethod
    def process_endpoint(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

    @staticmethod
    def sync_plugin_trigger_for_workflow(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

    @staticmethod
    def sync_plugin_trigger_relationships(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

    @staticmethod
    def dispatch_trigger(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

    @staticmethod
    def sync_trigger_subscriptions(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

    @staticmethod
    def delete_trigger_subscriptions(*args: Any, **kwargs: Any) -> NoReturn:
        TriggerService._removed()

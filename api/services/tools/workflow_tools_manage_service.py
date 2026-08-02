from __future__ import annotations

from typing import Any


class WorkflowToolManageService:
    @staticmethod
    def create_workflow_tool(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Workflow tool management removed")

    @staticmethod
    def update_workflow_tool(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Workflow tool management removed")

    @staticmethod
    def delete_workflow_tool(*args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Workflow tool management removed")

    @staticmethod
    def get_workflow_tool_by_tool_id(*args: Any, **kwargs: Any) -> Any:
        return None

    @staticmethod
    def get_workflow_tool_by_app_id(*args: Any, **kwargs: Any) -> Any:
        return None

    @staticmethod
    def list_single_workflow_tools(*args: Any, **kwargs: Any) -> list:
        return []

    @staticmethod
    def list_tenant_workflow_tools(*args: Any, **kwargs: Any) -> list:
        return []
